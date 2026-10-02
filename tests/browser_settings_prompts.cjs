const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../app/static/settings.js'), 'utf8');
const listeners = {};
let focused = false;
const field = {value: 'My saved custom instructions', focus() { focused = true; }};
const status = {textContent: ''};
const template = {content: {textContent: '# 角色与目标\nRecommended instructions'}};
const form = {
  dataset: {module: 'theory_evaluation'},
  querySelector(selector) {
    return ({'textarea[name="prompt"]': field, '[role="status"]': status,
      'template[data-default-prompt]': template, '[data-use-default-prompt]': button})[selector];
  },
  addEventListener(event, callback) { listeners[event] = callback; },
};
const button = {addEventListener(event, callback) { listeners['default-' + event] = callback; }};
const document = {querySelectorAll(selector) {
  assert.equal(selector, '[data-module]');
  return [form];
}};
vm.runInNewContext(source, {document});

assert.equal(field.value, 'My saved custom instructions', 'Opening Settings must preserve custom text');
listeners['default-click']();
assert.equal(field.value, '# 角色与目标\nRecommended instructions');
assert.equal(status.textContent, '已填入推荐模板，尚未保存。');
assert.equal(focused, true);
assert.equal(typeof listeners.submit, 'function', 'Saving remains a separate explicit action');
console.log('settings prompt replacement stays explicit');
