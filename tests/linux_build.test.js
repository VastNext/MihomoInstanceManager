'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const root = path.join(__dirname, '..');

test('Windows/Linux 原生构建，release 等待两者并聚合一次', () => {
  const workflow = fs.readFileSync(path.join(root,'.github/workflows/build.yml'),'utf8');
  assert.match(workflow, /ubuntu-24\.04/);
  assert.match(workflow, /windows-latest/);
  assert.match(workflow, /needs: \[build, linux, fnos.*\]/);
  assert.match(workflow, /uses: \.\/.github\/workflows\/build-fnos.yml/);
  assert.match(workflow, /\.fpk/);
  assert.equal((workflow.match(/gh release create/g)||[]).length, 1);
  assert.match(workflow, /download-artifact@v4/);
  const script = fs.readFileSync(path.join(root,'build-linux.sh'),'utf8');
  assert.match(script, /webview.platforms.gtk/);
  assert.match(script, /WebKit2/);
  assert.ok(!script.includes('rm -rf'));
});
