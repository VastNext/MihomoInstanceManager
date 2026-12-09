const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const docs = path.resolve(__dirname, '../docs');
const origin = 'https://vastnext.github.io/MihomoInstanceManager/';
const repository = 'https://github.com/VastNext/MihomoInstanceManager';
const sections = ['download', 'features', 'boundaries', 'quick-start', 'scenarios', 'faq', 'privacy'];
const pages = [
  { file: 'index.html', lang: 'zh-CN', url: origin, alternate: 'en/', name: 'Mihomo多实例管理器' },
  { file: 'en/index.html', lang: 'en', url: `${origin}en/`, alternate: '../', name: 'Mihomo Multi-Instance Manager' },
];

for (const page of pages) {
  test(`${page.lang}：页面元数据与双语链接完整`, () => {
    const html = fs.readFileSync(path.join(docs, page.file), 'utf8');
    assert.match(html, new RegExp(`<html lang="${page.lang}">`));
    assert.match(html, /<meta charset="utf-8">/);
    assert.match(html, /<meta name="viewport" content="width=device-width, initial-scale=1">/);
    assert.ok(html.match(/<title>([^<]+)<\/title>/)?.[1].includes(page.name));
    const description = html.match(/<meta name="description" content="([^"]+)">/)?.[1];
    assert.ok(description && description.length > 60);
    assert.ok(html.includes(`<link rel="canonical" href="${page.url}">`));
    assert.ok(html.includes(`<link rel="alternate" hreflang="zh-CN" href="${origin}">`));
    assert.ok(html.includes(`<link rel="alternate" hreflang="en" href="${origin}en/">`));
    assert.ok(html.includes(`<link rel="alternate" hreflang="x-default" href="${origin}">`));
    assert.match(html, new RegExp(`<a[^>]+href="${page.alternate.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}"[^>]+hreflang=`));
    assert.equal((html.match(/<h1[\s>]/g) || []).length, 1);
    assert.ok(!/noindex/i.test(html));
  });

  test(`${page.lang}：静态内容、导航、资源及锚点可直接访问`, () => {
    const html = fs.readFileSync(path.join(docs, page.file), 'utf8');
    const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map(match => match[1]);
    assert.equal(ids.length, new Set(ids).size, '页面 ID 不得重复');
    for (const id of sections) {
      assert.ok(html.includes(`<section id="${id}"`), `缺少章节 ${id}`);
      assert.ok(html.includes(`href="#${id}"`), `缺少导航 ${id}`);
    }
    assert.match(html, /class="skip-link" href="#main"/);
    assert.match(html, /<main id="main"/);
    assert.equal((html.match(/<details>/g) || []).length, 6);
    assert.ok(html.includes(`href="${repository}/releases/latest"`));
    assert.ok(html.includes(`href="${repository}"`));
    assert.ok(!/<script\b|<iframe\b|<form\b|<img\b|\son\w+=/i.test(html), '静态站不使用脚本、表单、嵌入或用户截图');
    for (const match of html.matchAll(/(?:href|src)="([^"]+)"/g)) {
      const href = match[1];
      if (/^https:\/\//.test(href)) continue;
      assert.ok(!/^(?:javascript:|http:|\/\/)/i.test(href));
      if (href.startsWith('#')) {
        assert.ok(ids.includes(href.slice(1)), `锚点不存在：${href}`);
      } else {
        const target = path.resolve(path.dirname(path.join(docs, page.file)), href);
        assert.ok(target === docs || target.startsWith(`${docs}${path.sep}`), `站内链接越界：${href}`);
        assert.ok(fs.existsSync(target), `本地资源不存在：${href}`);
        if (fs.statSync(target).isDirectory()) assert.ok(fs.existsSync(path.join(target, 'index.html')));
      }
    }
  });

  test(`${page.lang}：关键产品事实与示例完整`, () => {
    const html = fs.readFileSync(path.join(docs, page.file), 'utf8');
    const text = html.replace(/<[^>]+>/g, '');
    for (const fact of ['Windows amd64', 'WebView2', 'MihomoInstanceManager.exe', 'data/', '127.0.0.1:17891', '127.0.0.1:17892', 'HTTP', 'SOCKS5', 'TUN', 'auto', 'zh-CN']) {
      assert.ok(html.includes(fact), `缺少产品事实：${fact}`);
    }
    if (page.lang === 'zh-CN') {
      assert.match(html, /管理器自身[^<。]*单实例/);
      assert.match(html, /不接管 Windows 系统代理/);
      assert.match(html, /不保证[^<。]*实际公网出口[^<。]*不同/);
      assert.match(text, /v0\.2\.0 已支持语言设置/);
      assert.match(html, /订阅地址、节点凭据及日志/);
    } else {
      assert.match(html, /manager itself is single instance/i);
      assert.match(html, /does not take over the Windows system proxy/i);
      assert.match(html, /does not guarantee different public exit IPs/i);
      assert.match(text, /v0\.2\.0 includes language settings/i);
      assert.match(html, /subscription URLs, node credentials and logs/i);
    }
  });
}

test('双语章节结构与搜索描述对应且不重复', () => {
  const [zh, en] = pages.map(page => fs.readFileSync(path.join(docs, page.file), 'utf8'));
  const headings = html => [...html.matchAll(/<section id="([^"]+)"/g)].map(match => match[1]);
  assert.deepEqual(headings(zh), sections);
  assert.deepEqual(headings(en), sections);
  assert.notEqual(zh.match(/<title>(.*?)<\/title>/)[1], en.match(/<title>(.*?)<\/title>/)[1]);
  assert.notEqual(zh.match(/name="description" content="([^"]+)"/)[1], en.match(/name="description" content="([^"]+)"/)[1]);
});

test('共享样式支持窄屏、键盘焦点和减少动态效果，无远程依赖', () => {
  const css = fs.readFileSync(path.join(docs, 'site.css'), 'utf8');
  assert.match(css, /@media\s*\(max-width:/);
  assert.match(css, /:focus-visible/);
  assert.match(css, /prefers-reduced-motion/);
  assert.ok(!/@import|url\s*\(/i.test(css));
});

test('Pages 标记为空且 sitemap 只列出两种语言的正式地址', () => {
  assert.equal(fs.readFileSync(path.join(docs, '.nojekyll')).length, 0);
  const sitemap = fs.readFileSync(path.join(docs, 'sitemap.xml'), 'utf8');
  assert.match(sitemap, /xmlns="http:\/\/www.sitemaps.org\/schemas\/sitemap\/0.9"/);
  const urls = [...sitemap.matchAll(/<loc>([^<]+)<\/loc>/g)].map(match => match[1]);
  assert.deepEqual(urls, pages.map(page => page.url));
});

test('打包流水线运行完整测试并安全处理分支和标签文件名', () => {
  const workflow = fs.readFileSync(path.resolve(docs, '../.github/workflows/build.yml'), 'utf8');
  assert.match(workflow, /node --test\s*\n/);
  assert.match(workflow, /Python tests failed/);
  assert.match(workflow, /Node tests failed/);
  assert.match(workflow, /\$env:RELEASE_REF -replace/);
  assert.match(workflow, /\$env:PACKAGE_NAME/);
  assert.ok(!workflow.includes('MihomoInstanceManager-${{ github.ref_name }}'));
});
