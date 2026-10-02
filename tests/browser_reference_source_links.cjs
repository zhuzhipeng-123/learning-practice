const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../app/static/http.js'), 'utf8');
const context = {
  URL,
  document: {
    addEventListener() {},
    createElement(tag) { return {tagName:tag, textContent:'', href:''}; },
  },
};
context.window = context;
vm.createContext(context);
vm.runInContext(source, context);

function rendered(address) {
  const target = {children:[], append(...nodes) { this.children.push(...nodes); }};
  context.appendReferenceSource(target, address);
  return target.children.at(-1);
}

assert.equal(rendered('https://example.test:0/evidence').tagName, 'span',
  'A historical source rejected by server validation must remain inert');
assert.equal(rendered('https://example.test/a\u0085b').tagName, 'span',
  'Unicode whitespace in a historical source must remain inert');
assert.equal(rendered('https://user@example.test/evidence').tagName, 'span');
assert.equal(rendered('https://example.test/evidence').tagName, 'a');
console.log('Historical correction source links follow saved-source validation');
