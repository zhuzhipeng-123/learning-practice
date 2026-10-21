const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '../app/plugins/knowledge_interview/static/interview_setup.js'), 'utf8');

function node() {
  return {
    value:'', textContent:'', hidden:false, disabled:false, dataset:{}, children:[],
    append(...items) { this.children.push(...items); },
    replaceChildren(...items) { this.children = items; },
    after() {},
    setAttribute() {},
    addEventListener(type, callback) { this[`on${type}`] = callback; },
  };
}

function page(pendingOriginal) {
  const nodes = {
    '#interview-choice':node(), '#interview-mode':node(), '#interview-direction':node(),
    '#job-focus':node(), '#suggest-directions':node(), '#random-directions':node(),
    '#interview-result':node(), '#directions-status':node(), '#direction-options':node(),
  };
  nodes['#interview-choice'].querySelector = () => node();
  nodes['#job-focus'].value = 'Agent tools';
  const review = node(), classic = node();
  review.dataset.interviewPool = 'review'; classic.dataset.interviewPool = 'classic';
  review.after = value => { review.output = value; };
  classic.after = value => { classic.output = value; };
  const storage = new Map();
  if (pendingOriginal) storage.set('learning-interview-pool-original', pendingOriginal);
  const calls = [];
  const context = {
    document:{querySelector:selector => nodes[selector], querySelectorAll:() => [review, classic], createElement:node},
    location:{href:''}, Event:class {},
    learningStore:{get:key => storage.get(key) ?? null, set:(key,value) => storage.set(key,value)},
    bindDraft() {}, lockControls:() => () => {},
    async savedRequest(key, url, values) {
      calls.push({key, url, values});
      if (values.pool === 'original') return {session_id:'interview-one', message:''};
      return {session_id:null, fallback_available:true, message:'当前没有可用的标记经典题。可以从原题库随机开始。'};
    },
  };
  vm.createContext(context);
  vm.runInContext(script, context);
  return {classic, calls, context};
}

async function main() {
  const first = page();
  await first.classic.onclick();
  assert.equal(first.calls.length, 1);
  assert.equal(first.calls[0].values.pool, 'classic');
  assert.equal(first.context.location.href, '');
  const fallback = first.classic.output.children[0];
  assert.equal(fallback.textContent, '从原题库随机开始');
  await fallback.onclick();
  assert.equal(first.calls[1].values.pool, 'original');
  assert.equal(first.context.location.href, '/interview/interview-one');

  const pending = {path:'/api/interviews/pool', method:'POST', key:'original-key',
    values:{pool:'original', job_focus:'Earlier focus'}};
  const restored = page(pending);
  const retry = restored.classic.output.children[0];
  assert.equal(retry.textContent, '恢复上次原题请求');
  await retry.onclick();
  assert.equal(restored.calls[0].values.job_focus, 'Earlier focus');
  assert.equal(restored.context.location.href, '/interview/interview-one');
}

main().then(() => console.log('interview pool choice and recovery passed')).catch(error => {
  console.error(error); process.exitCode = 1;
});
