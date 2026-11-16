const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../app/plugins/review/static/review.js'), 'utf8');
const classicSource = fs.readFileSync(path.join(__dirname, '../app/static/classic.js'), 'utf8');

function page(withObserver, failFirst=false) {
  const requests = [], rendered = [], observers = [], failures = [];
  const targets = ['first', 'second'].map(id => ({
    dataset:{materialQuestion:id, materialVersion:`version-${id}`}, textContent:`Plain ${id}`,
  }));
  const context = {
    document:{
      querySelector:() => null,
      querySelectorAll:selector => selector === '[data-material-version]' ? targets : [],
    },
    requestJSON:async url => {
      requests.push(url);
      if (failFirst && requests.length === 1) throw new Error('temporary failure');
      return {materials:[]};
    },
    learningMaterials:{
      render:(target, materials, url, fallback) => rendered.push({target, fallback}),
      showLoadFailure:(target, retry) => failures.push({target, retry}),
    },
  };
  if (withObserver) context.IntersectionObserver = class {
    constructor(callback) { this.callback = callback; observers.push(this); }
    observe() {}
    unobserve() {}
    show(target) { this.callback([{target, isIntersecting:true}]); }
  };
  context.window = context;
  vm.createContext(context);
  vm.runInContext(source, context);
  return {targets, requests, rendered, observers, failures};
}

async function main() {
  const lazy = page(true);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(lazy.requests.length, 0, 'Offscreen questions must not request materials on page load');
  lazy.observers[0].show(lazy.targets[0]);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(lazy.requests.length, 1);
  assert.match(lazy.requests[0], /first\/versions\/version-first\/prompt-materials$/);
  assert.equal(lazy.rendered[0].fallback, 'Plain first');
  lazy.observers[0].show(lazy.targets[1]);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(lazy.requests.length, 2);

  const fallback = page(false);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(fallback.requests.length, 2, 'Older browsers still load structured prompts');
  const failed = page(true, true);
  failed.observers[0].show(failed.targets[0]);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(failed.failures.length, 1, 'A failed material request must offer a retry');
  failed.failures[0].retry();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(failed.requests.length, 2, 'Retry must fetch the same frozen question again');
  assert.equal(failed.rendered.length, 1);
  await classicToggle();
  console.log('Review materials load on demand');
}

async function classicToggle() {
  const calls = [], status = {textContent:''};
  const button = {dataset:{classicQuestion:'question-1', classicState:'0'}, disabled:false,
    textContent:'标为经典面试题', setAttribute(name, value) { this[name] = value; },
    closest() { return {querySelector:() => status}; },
    addEventListener(name, callback) { this[`on${name}`] = callback; }};
  let loseResponse = true, pending = null, latest = false;
  const context = {
    document:{
      querySelectorAll:selector => selector === '[data-classic-question]' ? [button] : [],
    },
    learningStore:{get:() => pending},
    savedRequest:async (key, url, values) => {
      calls.push({url, values});
      pending = {values};
      if (loseResponse) {
        loseResponse = false;
        const error = new Error('response lost'); error.pending = pending; throw error;
      }
      if (values.expected_is_classic !== latest) {
        pending = null;
        const error = new Error('经典标记已在另一页面更改'); error.status = 409; throw error;
      }
      latest = values.is_classic; pending = null;
      return {is_classic:values.is_classic};
    },
    requestJSON:async () => ({is_classic:latest}),
  };
  context.window = context;
  vm.createContext(context);
  vm.runInContext(classicSource, context);
  await button.onclick();
  assert.equal(button.dataset.classicState, '0');
  assert.match(status.textContent, /再次点击/);
  assert.equal(button.textContent, '恢复上次经典标记');
  await button.onclick();
  assert.equal(button.dataset.classicState, '1');
  assert.equal(button.textContent, '取消经典标记');
  await button.onclick();
  assert.equal(button.dataset.classicState, '0');
  assert.deepEqual(calls.map(call => call.values.is_classic), [true, true, false]);
  assert.deepEqual(calls.map(call => call.values.expected_is_classic), [false, false, true]);
  assert(calls.every(call => call.url === '/api/questions/question-1/classic'));
  latest = true;
  await button.onclick();
  assert.equal(button.dataset.classicState, '1');
  assert.match(status.textContent, /另一页面/);
}

main().catch(error => { console.error(error); process.exitCode = 1; });
