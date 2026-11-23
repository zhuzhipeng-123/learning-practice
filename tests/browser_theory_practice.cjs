const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {randomUUID} = require('node:crypto');

const source = filename => fs.readFileSync(path.join(__dirname, '..', 'app', 'static', filename), 'utf8');
const makeStorage = contents => {
  const entries = new Map(contents);
  return {getItem:key => entries.get(key), setItem:(key, value) => entries.set(key, value),
    removeItem:key => entries.delete(key), entries};
};

function page(shared, session, fetch) {
  const context = vm.createContext({console, module:{exports:{}}, AbortController, fetch, setTimeout, clearTimeout,
    localStorage:shared, sessionStorage:session, crypto:{randomUUID}, document:{addEventListener() {}}});
  context.window = context;
  vm.runInContext(source('http.js'), context);
  vm.runInContext(source('theory_practice.js'), context);
  return context;
}

async function verifyBackgroundList() {
  const pending = '[data-design-pending]';
  const makeRow = taskId => {
    const heading = {textContent: '原题'};
    const status = {textContent: '正在整理问法'};
    return {dataset:{taskId, designPending:''}, isConnected:true, heading, status,
      querySelector:selector => selector === 'h3' ? heading : status};
  };
  const rows = [makeRow('ready'), makeRow('fallback')];
  const waiting = () => rows.filter(row => 'designPending' in row.dataset);
  const notice = {hidden:true, parentElement:{querySelector:() => waiting()[0]}};
  const timers = [];
  let finished = false;
  const context = vm.createContext({
    document:{hidden:false, querySelector:selector => selector === '[data-theory-background]'
      ? notice : selector === pending ? waiting()[0] : {}, querySelectorAll:waiting, addEventListener() {}},
    MutationObserver:class { observe() {} },
    setTimeout:callback => timers.push(callback),
    requestJSON:async url => !finished ? {status:'running'} : url.endsWith('/ready/theory-design')
      ? {status:'ready', public:{parts:[{question:'整理后的问法'}]}}
      : {status:'failed', error_code:'model_failed'},
  });
  vm.runInContext(source('theory_queue.js'), context);
  assert.equal(notice.hidden, false);
  await timers.shift()();
  assert.equal(waiting().length, 2);
  assert.equal(notice.hidden, false);
  finished = true;
  await timers.shift()();
  assert.equal(rows[0].heading.textContent, '整理后的问法');
  assert.equal(rows[1].heading.textContent, '原题');
  assert.match(rows[1].status.textContent, /可按原题练习/);
  assert.equal(waiting().length, 0);
  assert.equal(notice.hidden, true);
  assert.equal(timers.length, 0);
}

async function verify() {
  await verifyBackgroundList();
  const shared = makeStorage();
  const requests = [];
  const respond = async (url, options) => {
    requests.push({url, key:options.headers['Idempotency-Key'], values:JSON.parse(options.body)});
    if (requests.length === 1) throw new Error('Response lost');
    return {ok:true, text:async () => '{"revision":2}'};
  };
  const first = page(shared, makeStorage(), respond);
  const {sameProgress, rebaseProgress, savedText} = first.module.exports;
  const part = (key, answer, state='answered') => ({part_key:key, state, answer_text:answer});
  const local = {base:{revision:1, answers:[part('p1','原文'), part('p2','旧二')], note:'旧备注'},
    working:{answers:[part('p1','本页新文😀\n'), part('p2','旧二')], note:'旧备注'}};
  const remote = {revision:2, answers:[part('p1','他页修改'), part('p2','他页新增')], note:'他页备注'};
  const combined = rebaseProgress(local, remote);
  assert.equal(combined.answers[0].answer_text, '本页新文😀\n');
  assert.equal(combined.answers[1].answer_text, '他页新增');
  assert.equal(combined.note, '他页备注');
  assert(!sameProgress(combined, remote));
  assert.equal(local.base.answers[0].answer_text, '原文');

  const key = 'learning-theory-write-t1:d1', route = '/api/tasks/t1/theory-design/draft';
  const body = {design_id:'d1', expected_revision:1, ...local.working};
  await assert.rejects(first.savedRequest(key, route, body, 'PUT', first.tabLearningStore),
    error => error.pending?.values.note === '旧备注');
  const pending = first.tabLearningStore.get(key);
  const duplicate = page(shared, makeStorage(first.sessionStorage.entries), respond);
  await duplicate.savedRequest(key, route, duplicate.tabLearningStore.get(key).values, 'PUT', duplicate.tabLearningStore);
  assert.equal(duplicate.tabLearningStore.get(key), null);
  assert.equal(first.tabLearningStore.get(key).key, pending.key);
  assert.deepEqual(requests[0], requests[1]);
  assert.equal(first.learningStore.get(key), null);
  await duplicate.savedRequest(key, route, {design_id:'d1', expected_revision:2, ...combined}, 'PUT', duplicate.tabLearningStore);
  assert.notEqual(requests[2].key, pending.key);
  assert.equal(first.tabLearningStore.get(key).key, pending.key);

  const literal = '<img src=x onerror=alert(1)>';
  assert.match(savedText({scope_note:'局部', shared_context:'背景', parts:[{...part('p1', literal), question:literal}],
    part_feedback:[{part_key:'p1', verdict:'needs_review', feedback:literal}]}), /<img src=x onerror=alert\(1\)>/);
  console.log('Guided wording: per-tab frozen requests, explicit rebase and verbatim saved evidence passed');
}
verify().catch(error => { console.error(error); process.exitCode = 1; });
