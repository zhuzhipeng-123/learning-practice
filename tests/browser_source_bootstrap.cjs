const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../app/plugins/sources/static/source_bootstrap.js'), 'utf8');

function mount(reply) {
  const calls = [];
  const button = {disabled:false, addEventListener(type, handler) {this[`on${type}`] = handler;}};
  const status = {hidden:true, textContent:'', children:[], append(...items) {this.children.push(...items);}};
  const document = {
    querySelector(selector) {return selector === '#retry-source-config' ? button : status;},
    createElement(tag) {return {tag, href:'', textContent:''};},
  };
  const context = {document,
    lockControls(controls) {controls.forEach(control => {control.disabled = true;});
      return () => controls.forEach(control => {control.disabled = false;});},
    async requestJSON(url, options) {calls.push({url, options}); return reply();},
  };
  vm.createContext(context);
  vm.runInContext(source, context);
  return {button, status, calls};
}

async function main() {
  const success = mount(() => ({source_count: 3}));
  await success.button.onclick();
  assert.equal(success.calls.length, 1);
  assert.equal(success.calls[0].url, '/api/sources/bootstrap');
  assert.equal(success.calls[0].options.method, 'POST');
  assert.equal(success.calls[0].options.headers['X-Requested-With'], 'learning-practice');
  assert.match(success.status.textContent, /3 个来源/);
  assert.ok(success.status.children.some(item => item.href === '/sources'));
  assert.equal(success.button.disabled, false);

  const rejected = mount(() => {const error = new Error('配置格式错误'); error.definitelyRejected = true; throw error;});
  await rejected.button.onclick();
  assert.match(rejected.status.textContent, /配置格式错误/);
  assert.match(rejected.status.textContent, /修正/);
  assert.equal(rejected.button.disabled, false);

  const unknown = mount(() => {throw new Error('等待响应超时');});
  await unknown.button.onclick();
  assert.match(unknown.status.textContent, /刷新页面核对/);
  assert.equal(unknown.button.disabled, false);
  console.log('source bootstrap recovery: success, rejection and uncertain response passed');
}

main().catch(error => {console.error(error); process.exitCode = 1;});
