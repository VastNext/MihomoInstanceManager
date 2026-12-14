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
  summaryMetric, portError, updateSummaryDom, openErrorDialog, loadLog, pollDyn, call,
  pickNode, loadProxies, selectInstance, refreshInstances, togglePower, bind,
  setLanguage: v => { uiLanguage = v; },
  setPage: v => { page = v; },
  setRules: v => { rules = v; },
  getLanguage: () => uiLanguage,
  setDyn: v => { dyn = v; },
  getEl: id => $(id),
  setInstances: v => { instances = v; },
  getInstances: () => instances,
  setCurrent: v => { current = v; },
  setTab: v => { tab = v; },
  setGroup: v => { groupName = v; },
  setProxyData: v => { proxyData = v; },
  setCall: fn => { call = fn; },
  setBusy: id => { busyIds.add(id); },
  setUpdating: id => { updatingIds.add(id); },
  setLatency: v => { delayState().latency = v; },
  bumpGen: () => { delayState().gen++; },
  getState: (id=current) => ({ latency: { ...delayState(id).latency }, busy: delayState(id).busy, gen: delayState(id).gen }),
};
`;

test('Linux 设置显示系统语言和安全退出提示，不显示 Windows 防火墙', async () => {
  const ui = loadUi();
  ui.setCall(async () => ({platform:'linux', language:'zh-CN', resolved_language:'zh-CN'}));
  await ui.loadAppSettings();
  assert.equal(ui.t('跟随 Windows 系统语言'), '跟随系统语言');
  assert.match(ui.t('决定点击窗口 ✕ 后应用的去向。'), /Linux.*停止/);
  assert.ok(!ui.t('已开启局域网代理，请检查 Windows 防火墙。').includes('Windows'));
  const settings = ui.settingsView();
  assert.match(settings, /<option value="tray" disabled>/);
  assert.match(ui.settingsView(), /Linux 不支持隐藏到托盘/);
});

test('macOS 复用全局设置并正确关闭选择框，Windows 仍可选择托盘', async () => {
  const ui = loadUi();
  assert.match(ui.settingsView(), /<option value="tray">[^<]+<\/option><\/select>/);
  ui.setCall(async () => ({platform:'darwin', resolved_language:'en'}));
  await ui.loadAppSettings();
  assert.match(ui.settingsView(), /<option value="tray" disabled>[^<]+<\/option><\/select>/);
  assert.doesNotMatch(ui.settingsView(), /Windows|Linux/);
});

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

function loadUi(trackView = false) {
  const elements = new Map();
  const viewElements = new Map();
  const dynamicIds = new Set([...script.matchAll(/\bid="([\w-]+)"/g)].map(m => m[1]));
  const main = makeElement('main');
  let markup = '';
  if (trackView) Object.defineProperty(main, 'innerHTML', {
    get: () => markup,
    set(value) {
      markup = value;
      viewElements.clear();
      for (const [, id] of value.matchAll(/\bid="([\w-]+)"/g)) viewElements.set(id, makeElement(id));
    },
  });
  elements.set('main', main);
  const document = {
    documentElement: { lang: '' },
    getElementById(id) {
      if (trackView && dynamicIds.has(id)) return viewElements.get(id) || null;
      if (!elements.has(id)) elements.set(id, makeElement(id));
      return elements.get(id);
    },
    querySelectorAll(selector) {
      if (selector === '[data-group]') return [...viewElements.values()].filter(el => el.dataset.group);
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

test('实例首页明确展示删除入口且点击后需要确认', async () => {
  const ui = readyUi(true);
  ui.setInstances([{ ...instance, running: false }]);
  ui.render();
  assert.match(ui.getEl('main').innerHTML, /id="delete-instance"[^>]*>删除实例/);
  const calls = [];
  ui.setCall(async name => { calls.push(name); return []; });
  const done = ui.getEl('delete-instance').onclick();
  assert.equal(ui.getEl('confirm-title').textContent, '删除实例');
  assert.equal(calls.length, 0);
  ui.getEl('confirm-ok').onclick();
  await done;
  assert.deepEqual(calls, ['delete_instance', 'list_instances']);
});

test('已停止实例的删除按钮紧邻实例设置左侧且同属标题操作区', () => {
  const ui = readyUi();
  const markup = ui.mainView({ ...instance, running: false });
  assert.match(markup, /<div class="flex"><button id="delete-instance"[^>]*>删除实例…<\/button><button id="edit">/);
  assert.equal((markup.match(/id="delete-instance"/g) || []).length, 1);
});

for (const state of ['stopped', 'running', 'starting', 'stopping']) {
  test(`首页和实例设置删除入口显示遵循 ${state} 状态`, () => {
    const ui = readyUi();
    const x = { ...instance, running: state === 'running' || state === 'stopping' };
    ui.setInstances([x]);
    if (state === 'starting' || state === 'stopping') ui.setBusy(x.id);
    ui.setTab('设置');
    const main = ui.mainView(x);
    const settings = ui.otherView(x);
    if (state === 'stopped') {
      assert.match(main, /id="delete-instance"/);
      assert.match(settings, /id="delete"/);
    } else {
      assert.doesNotMatch(main, /id="delete-instance"|id="delete"/);
      assert.doesNotMatch(settings, /id="delete"/);
    }
  });
}

test('已停止实例更新期间两个删除入口禁用且不弹确认或调用后端', async () => {
  const ui = readyUi();
  const x = { ...instance, running: false };
  ui.setInstances([x]);
  ui.setUpdating(x.id);
  ui.setTab('设置');
  assert.match(ui.mainView(x), /id="delete-instance"[^>]*\bdisabled\b/);
  assert.match(ui.otherView(x), /id="delete"[^>]*\bdisabled\b/);
  ui.setCall(async () => { assert.fail('更新期间不能删除实例'); });
  await ui.deleteInstance(x.id);
  assert.equal(ui.getEl('confirm-title').textContent, '');
});

test('设置按需加载订阅真实地址，不写入实例列表并提交来源', async () => {
  const ui = readyUi(true);
  const calls = [];
  ui.setCall(async (name, ...args) => {
    calls.push([name, ...args]);
    if (name === 'get_instance_settings') return { source_type: 'url', source: 'https://example.com/old?key=example' };
    if (name === 'list_instances') return [instance];
  });
  ui.setTab('设置'); ui.render(); await tick();
  assert.equal(ui.getEl('edit-source').value, 'https://example.com/old?key=example');
  ui.getEl('edit-name').value = instance.name;
  ui.getEl('edit-port').value = instance.proxy_port;
  ui.getEl('edit-control').value = instance.controller_port;
  ui.getEl('edit-source').value = ' https://example.org/new ';
  await ui.saveSettings(instance);
  assert.deepEqual(calls.find(x => x[0] === 'save_settings'),
    ['save_settings', instance.id, instance.name, instance.proxy_port, instance.controller_port, 'https://example.org/new']);
  assert.match(ui.getEl('toast').textContent, /更新订阅/);
  assert.doesNotMatch(ui.mainView(instance), /example\.org/);
});

test('本地文件设置没有订阅地址输入框', () => {
  const ui = readyUi(); ui.setTab('设置');
  assert.doesNotMatch(ui.otherView({ ...instance, source_type: 'file' }), /id="edit-source"/);
});

test('订阅地址读取失败不能覆盖来源，迟到响应不能污染其他实例设置', async () => {
  const ui = readyUi(true);
  const calls = [];
  ui.setCall(async name => { calls.push(name); throw new Error('读取失败'); });
  ui.setTab('设置'); ui.render(); await tick();
  ui.getEl('edit-name').value = instance.name;
  ui.getEl('edit-port').value = instance.proxy_port;
  ui.getEl('edit-control').value = instance.controller_port;
  await ui.saveSettings(instance);
  assert.ok(!calls.includes('save_settings'));
  assert.match(ui.getEl('settings-error').textContent, /重新打开/);

  let resolveOld;
  ui.setCall(() => new Promise(resolve => { resolveOld = resolve; }));
  ui.render();
  const other = { ...instance, id: 'b', source_type: 'file' };
  ui.setInstances([instance, other]); ui.setCurrent('b'); ui.render();
  resolveOld({ source_type: 'url', source: 'https://example.org/old' });
  await tick();
  assert.equal(ui.getEl('edit-source'), null);
  assert.doesNotMatch(ui.getEl('main').innerHTML, /example\.org/);
});

test('非法订阅地址不保存，保存失败保留用户输入和错误', async () => {
  const ui = readyUi(true);
  let saves = 0;
  ui.setCall(async name => {
    if (name === 'get_instance_settings') return { source_type: 'url', source: 'https://example.org/old' };
    if (name === 'save_settings') { saves++; throw new Error('写入失败'); }
  });
  ui.setTab('设置'); ui.render(); await tick();
  ui.getEl('edit-name').value = instance.name;
  ui.getEl('edit-port').value = instance.proxy_port;
  ui.getEl('edit-control').value = instance.controller_port;
  ui.getEl('edit-source').value = 'file:///local';
  await ui.saveSettings(instance);
  assert.equal(saves, 0);
  ui.getEl('edit-source').value = 'https://example.org?key=example';
  await ui.saveSettings(instance);
  assert.equal(saves, 1);
  assert.equal(ui.getEl('settings-error').textContent, '写入失败');
  assert.equal(ui.getEl('edit-source').value, 'https://example.org?key=example');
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

function readyUi(trackView) {
  const ui = loadUi(trackView);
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

test('全局设置返回按钮保留当前实例和标签，且中英文均可见', async () => {
  const ui = readyUi(true);
  let language = 'zh-CN';
  ui.setCall(async name => {
    if (name === 'get_app_settings') return { resolved_language: language };
    if (name === 'get_close_behavior') return 'exit';
    if (name === 'read_log') return 'instance log';
  });
  ui.setTab('日志');
  ui.render();
  for (const [locale, label] of [['zh-CN', '返回工作区'], ['en', 'Back to Workspace']]) {
    language = locale;
    ui.setLanguage(locale);
    ui.getEl('nav-settings').onclick();
    assert.match(ui.getEl('main').innerHTML, new RegExp(`id="settings-back"[^>]*>[\\s\\S]*?${label}</button>`));
    ui.getEl('settings-back').onclick();
    await tick();
    assert.equal(ui.getEl('breadcrumb').textContent, instance.name);
    assert.equal(ui.getEl('log-box').textContent, 'instance log');
  }
});

test('没有实例时仍可从全局设置返回空工作区', () => {
  const ui = loadUi(true);
  ui.setCall(async () => ({}));
  ui.render();
  ui.getEl('nav-settings').onclick();
  assert.ok(ui.getEl('settings-back'));
  ui.getEl('settings-back').onclick();
  assert.ok(ui.getEl('empty-add'));
  assert.equal(ui.getEl('settings-back'), null);
});

test('进入全局设置后，迟到的日志响应不会写入已卸载的页面', async () => {
  const ui = readyUi(true);
  let finishLog;
  ui.setCall(async name => {
    if (name === 'read_log') return new Promise(resolve => { finishLog = resolve; });
    return name === 'get_close_behavior' ? 'exit' : {};
  });
  ui.setTab('日志');
  ui.render();
  const pending = ui.loadLog();
  ui.getEl('nav-settings').onclick();
  finishLog('old log');
  await pending;
  assert.equal(ui.getEl('log-box'), null);
});

test('连接轮询完成时不重绘全局设置或清除未保存的输入', async () => {
  const ui = readyUi(true);
  let finishPoll;
  ui.setCall(async name => {
    if (name === 'dynamic') return new Promise(resolve => { finishPoll = resolve; });
    return name === 'get_close_behavior' ? 'exit' : {};
  });
  ui.render();
  ui.setTab('连接');
  const pending = ui.pollDyn();
  ui.getEl('nav-settings').onclick();
  await tick();
  const input = ui.getEl('download-proxy');
  input.value = 'http://127.0.0.1:17890';
  finishPoll({ down: 1, up: 0, count: 0, list: [] });
  await pending;
  assert.equal(ui.getEl('download-proxy'), input);
  assert.equal(input.value, 'http://127.0.0.1:17890');
});

test('快速返回并重进设置时，旧读取不能覆盖新页面或语言', async () => {
  const ui = readyUi(true);
  const appReads = [], closeReads = [];
  ui.setCall(name => new Promise(resolve => {
    (name === 'get_app_settings' ? appReads : closeReads).push(resolve);
  }));
  ui.render();
  ui.getEl('nav-settings').onclick();
  assert.ok(ui.getEl('settings-back'));
  ui.getEl('settings-back').onclick();
  ui.getEl('nav-settings').onclick();
  appReads[1]({ resolved_language: 'zh-CN', download_proxy: '' });
  closeReads[1]('tray');
  await tick();
  appReads[0]({ resolved_language: 'en', download_proxy: 'http://old:7890' });
  closeReads[0]('exit');
  await tick();
  assert.equal(ui.getLanguage(), 'zh-CN');
  assert.equal(ui.getEl('download-proxy').value, '');
  assert.equal(ui.getEl('close-behavior').value, 'tray');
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

test('切换实例后，进行中的批量结果不能污染其他实例', async () => {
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

test('单节点测试在失效后丢弃结果', async () => {
  const ui = readyUi();
  let resolveCall;
  ui.setCall(() => new Promise(resolve => { resolveCall = resolve; }));
  const done = ui.retestNode('n1');
  await tick();
  ui.setCurrent('other');
  ui.bumpGen();
  resolveCall({ status: 'ok', delay: 10 });
  await done;
  assert.notEqual(ui.getState().latency.n1?.status, 'ok');
});

test('延迟回归：切换节点刷新策略仍保留成功、超时和失败结果', async () => {
  const ui = readyUi(true);
  const results = { n1: { status: 'ok', delay: 42 }, n2: { status: 'timeout' }, n3: { status: 'error', error: '失败原因' } };
  ui.setLatency(results);
  const calls = [];
  ui.setCall(async (name, ...args) => {
    calls.push([name, ...args]);
    if (name === 'proxies') return { ...proxyData, groups: [{ ...proxyData.groups[0], now: 'n2' }] };
  });
  await ui.pickNode('n2');
  assert.deepEqual(JSON.parse(JSON.stringify(ui.getState().latency)), results);
  assert.match(ui.getEl('nodes').innerHTML, /42 ms/);
  assert.deepEqual(calls.map(x => x[0]), ['choose_node', 'proxies']);
});

test('延迟回归：实例来回切换隔离同名节点，页面和策略刷新不清除结果', async () => {
  const ui = readyUi(true);
  ui.setInstances([instance, { ...instance, id: 'b' }]);
  ui.setCall(async name => name === 'proxies' ? proxyData : {});
  ui.setLatency({ n1: { status: 'ok', delay: 42 } });
  await ui.selectInstance('b'); await tick();
  assert.equal(ui.getState().latency.n1, undefined);
  await ui.retestNode('n1');
  await ui.selectInstance('a'); await tick();
  assert.equal(ui.getState().latency.n1?.delay, 42);
  ui.getEl('nav-settings').onclick(); ui.getEl('settings-back').onclick();
  await ui.loadProxies();
  assert.equal(ui.getState().latency.n1?.delay, 42);
});

test('延迟回归：策略组点击保留全部节点结果', () => {
  const ui = readyUi(true); ui.render();
  const group = ui.getEl('nodes'); group.dataset.group = '另一个组';
  ui.setLatency({ n1: { status: 'ok', delay: 42 } });
  ui.bind(); group.onclick();
  assert.equal(ui.getState().latency.n1?.delay, 42);
});

test('延迟回归：新批量测试清除本实例旧组结果，不清除其它实例', async () => {
  const ui = readyUi();
  ui.setInstances([instance, { ...instance, id: 'b' }]);
  ui.setCall(async name => name === 'proxies' ? proxyData : { status: 'ok', delay: 7 });
  ui.setLatency({ old: { status: 'ok', delay: 99 } });
  await ui.selectInstance('b'); await tick();
  await ui.retestNode('n1');
  await ui.selectInstance('a'); await tick();
  await ui.testDelay();
  assert.equal(ui.getState().latency.old, undefined);
  await ui.selectInstance('b'); await tick();
  assert.equal(ui.getState().latency.n1?.delay, 7);
});

test('延迟回归：停止操作等待中切换实例，只失效被停止实例', async () => {
  const ui = readyUi();
  const other = { ...instance, id: 'b' };
  ui.setInstances([instance, other]);
  let stop;
  ui.setCall(async name => {
    if (name === 'stop_instance') return new Promise(resolve => { stop = resolve; });
    if (name === 'list_instances') return [{ ...instance, running: false }, other];
    if (name === 'proxies') return proxyData;
    return { status: 'ok', delay: 18 };
  });
  ui.setLatency({ n1: { status: 'ok', delay: 42 } });
  const pending = ui.togglePower();
  await ui.selectInstance('b'); await tick(); await ui.retestNode('n1');
  stop(true); await pending;
  assert.equal(ui.getState().latency.n1?.delay, 18);
  await ui.selectInstance('a');
  assert.equal(ui.getState().latency.n1, undefined);
});

test('延迟回归：停止重启后迟到的单节点响应不能覆盖新结果', async () => {
  const ui = readyUi();
  let running = true, finishOld;
  ui.setCall(async name => {
    if (name === 'test_node_delay') return new Promise(resolve => { finishOld = resolve; });
    if (name === 'stop_instance') running = false;
    if (name === 'start_instance') running = true;
    if (name === 'list_instances') return [{ ...instance, running }];
    if (name === 'proxies') return proxyData;
    return true;
  });
  const pending = ui.retestNode('n1'); await tick();
  await ui.togglePower(); await ui.togglePower(); await tick();
  assert.equal(ui.getState().latency.n1, undefined);
  ui.setLatency({ n1: { status: 'ok', delay: 8 } });
  finishOld({ status: 'ok', delay: 999 }); await pending;
  assert.equal(ui.getState().latency.n1.delay, 8);
});

test('延迟回归：轮询观察停止时失效后台实例，列表读取失败不清缓存', async () => {
  const ui = readyUi();
  const other = { ...instance, id: 'b' };
  ui.setInstances([instance, other]);
  ui.setLatency({ n1: { status: 'ok', delay: 42 } });
  ui.setCall(async name => name === 'proxies' ? proxyData : { status: 'ok', delay: 18 });
  await ui.selectInstance('b'); await tick(); await ui.retestNode('n1');
  ui.setCall(async name => {
    if (name === 'list_instances') return [{ ...instance, running: false }, other];
    return { down: 0, up: 0, count: 0, list: [] };
  });
  await ui.pollDyn();
  assert.equal(ui.getState().latency.n1?.delay, 18);
  assert.equal(ui.getState('a').latency.n1, undefined);
  ui.setCall(async () => { throw new Error('暂时不可用'); });
  await ui.refreshInstances();
  assert.equal(ui.getState().latency.n1?.delay, 18);
  await ui.selectInstance('a');
  assert.equal(ui.getState().latency.n1, undefined);
});

test('延迟回归：切换实例后后台测速完成仍归属原实例', async () => {
  const ui = readyUi();
  ui.setInstances([instance, { ...instance, id: 'b' }]);
  let finish;
  ui.setCall(async name => {
    if (name === 'proxies') return proxyData;
    return new Promise(resolve => { finish = resolve; });
  });
  const pending = ui.retestNode('n1'); await tick();
  await ui.selectInstance('b'); await tick();
  finish({ status: 'ok', delay: 42 }); await pending;
  assert.equal(ui.getState().latency.n1, undefined);
  await ui.selectInstance('a'); await tick();
  assert.equal(ui.getState().latency.n1?.delay, 42);
});

test('延迟回归：停止后批量迟到响应不继续队列，重启仍无旧结果', async () => {
  const ui = readyUi();
  let running = true;
  const pending = [];
  ui.setCall(async name => {
    if (name === 'test_node_delay') return new Promise(resolve => pending.push(resolve));
    if (name === 'stop_instance') running = false;
    if (name === 'start_instance') running = true;
    if (name === 'list_instances') return [{ ...instance, running }];
    if (name === 'proxies') return proxyData;
    return true;
  });
  const done = ui.testDelay(); await tick();
  assert.equal(pending.length, 4);
  await ui.togglePower(); await ui.togglePower(); await tick();
  for (const finish of pending) finish({ status: 'ok', delay: 999 });
  await done;
  assert.equal(pending.length, 4);
  assert.equal(Object.keys(ui.getState().latency).length, 0);
  assert.equal(ui.getState().busy, false);
});

test('延迟回归：新测试令牌阻止旧单节点响应覆盖新批量结果', async () => {
  const ui = readyUi();
  let finish;
  ui.setCall(() => new Promise(resolve => { finish = resolve; }));
  const pending = ui.retestNode('n1'); await tick();
  ui.setCall(async () => ({ status: 'ok', delay: 8 }));
  await ui.testDelay();
  finish({ status: 'ok', delay: 999 }); await pending;
  assert.equal(ui.getState().latency.n1.delay, 8);
});

test('延迟复审：轮询观察停止后代理页清除旧毫秒和测试中显示', async () => {
  for (const testing of [false, true]) {
    const ui = readyUi(true);
    const finishes = [];
    ui.setCall(async name => {
      if (name === 'test_node_delay') return new Promise(resolve => { finishes.push(resolve); });
      if (name === 'list_instances') return [{ ...instance, running: false }];
      throw new Error('停止后不应读取连接');
    });
    let pending;
    if (testing) pending = ui.testDelay();
    else { ui.setLatency({ n1: { status: 'ok', delay: 42 } }); ui.render(); }
    assert.match(testing ? ui.getEl('main').innerHTML : ui.getEl('nodes').innerHTML,
      testing ? /测试中/ : /42 ms/);
    await ui.pollDyn();
    assert.doesNotMatch(ui.getEl('nodes').innerHTML, /42 ms|测试中/);
    assert.doesNotMatch(ui.getEl('main').innerHTML, /测试中…/);
    assert.match(ui.getEl('main').innerHTML, /id="test"[^>]*disabled/);
    assert.match(ui.getEl('main').innerHTML, /核心未运行/);
    if (pending) { for (const finish of finishes) finish({ status: 'ok', delay: 999 }); await pending; }
  }
});

test('延迟复审：启动前旧列表晚到不回退运行状态或清除新测速', async () => {
  const ui = readyUi(true);
  ui.setInstances([{ ...instance, running: false }]);
  let finishOld, reads = 0;
  ui.setCall(async name => {
    if (name === 'list_instances') {
      if (++reads === 1) return new Promise(resolve => { finishOld = resolve; });
      return [instance];
    }
    if (name === 'proxies') return proxyData;
    if (name === 'test_node_delay') return { status: 'ok', delay: 8 };
    return true;
  });
  const old = ui.refreshInstances();
  await ui.togglePower(); await tick();
  await ui.retestNode('n1');
  assert.equal(ui.getState().latency.n1.delay, 8);
  finishOld([{ ...instance, running: false }]); await old;
  assert.equal(ui.getInstances()[0].running, true);
  assert.equal(ui.getState().latency.n1?.delay, 8);
});

test('延迟复审：电源操作开始即拒绝此前列表，旧错误不提示', async () => {
  for (const rejectOld of [false, true]) {
    const ui = readyUi();
    let finishOld, failOld, finishStop;
    ui.setCall(async name => {
      if (name === 'list_instances') return new Promise((resolve, reject) => { finishOld = resolve; failOld = reject; });
      if (name === 'stop_instance') return new Promise(resolve => { finishStop = resolve; });
      if (name === 'proxies') return proxyData;
    });
    const old = ui.refreshInstances();
    const stop = ui.togglePower();
    ui.getEl('toast').textContent = '';
    if (rejectOld) failOld(new Error('旧列表错误'));
    else finishOld([{ ...instance, running: false }]);
    await old;
    assert.equal(ui.getInstances()[0].running, true);
    assert.notEqual(ui.getEl('toast').textContent, '旧列表错误');
    ui.setCall(async () => [{ ...instance, running: false }]);
    finishStop(true); await stop;
  }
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
