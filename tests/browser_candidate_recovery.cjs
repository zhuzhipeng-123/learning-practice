const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.join(__dirname, '..');
const source = fs.readFileSync(path.join(root, 'app/plugins/sources/static/candidate.js'), 'utf8');

function node(dataset = {}) {
  return {dataset, disabled:false, hidden:true, textContent:'', children:[],
    append(...items) {this.children.push(...items);},
    closest() {return null;},
    setAttribute() {},
    addEventListener(type, handler) {this[`on${type}`] = handler;}};
}

function mount(saved, reply, selected = 'old-question', cardVisible = true) {
  const approve = node({candidateId:'candidate-1', candidateAction:'approve'});
  const reject = node({candidateId:'candidate-1', candidateAction:'reject'});
  const retry = node({candidateRetry:'candidate-1'});
  const output = node();
  const choice = node(); choice.value = selected;
  const recovery = node();
  const recoveryList = node();
  const candidateSection = node();
  const controls = [approve, reject, retry, choice];
  const card = {querySelectorAll:() => controls,
    querySelector:selector => selector === 'summary' ? {textContent:'Candidate prompt'} : null};
  approve.closest = reject.closest = retry.closest = () => cardVisible ? card : null;
  const document = {
    querySelectorAll(selector) {
      if (selector === '[data-candidate-action]') return cardVisible ? [approve, reject] : [];
      if (selector === '[data-candidate-retry]') return cardVisible ? [retry] : [];
      return [];
    },
    querySelector(selector) {
      if (selector === '#candidate-recovery') return recovery;
      if (selector === '#candidate-recovery-list') return recoveryList;
      if (selector === '#pending-candidates') return candidateSection;
      if (selector === '[data-candidate-result="candidate-1"]') return cardVisible ? output : null;
      if (selector === '[data-candidate-match="candidate-1"]') return cardVisible ? choice : null;
      if (selector === '[data-candidate-retry="candidate-1"]') return cardVisible ? retry : null;
      return null;
    },
    createElement(tag) {const element = node(); element.tag = tag; return element;},
  };
  const calls = [];
  const learningStore = {
    get(key) {return saved.get(key) || null;},
    set(key, value) {saved.set(key, value);},
    remove(key) {saved.delete(key);},
  };
  const context = {document, learningStore,
    lockControls(items) {items.forEach(item => {item.disabled = true;});
      return () => items.forEach(item => {item.disabled = false;});},
    async requestJSON(url, options) {calls.push({url, body:JSON.parse(options.body || '{}')}); return reply();},
    async savedRequest(key, url, body) {
      const previous = learningStore.get(key);
      const pending = previous || {path:url, values:body, method:'POST', key:'frozen-key'};
      if (previous && (previous.path !== url || JSON.stringify(previous.values) !== JSON.stringify(body)))
        throw new Error('上次请求尚未确认');
      learningStore.set(key, pending);
      try {const result = await context.requestJSON(url, {body:JSON.stringify(body)});
        learningStore.remove(key); return result;
      } catch (error) {if (error.definitelyRejected) learningStore.remove(key); throw error;}
    },
  };
  vm.createContext(context); vm.runInContext(source, context);
  return {approve, reject, retry, output, choice, calls, recovery, recoveryList, candidateSection, card};
}

async function main() {
  const saved = new Map();
  const first = mount(saved, () => {throw new Error('等待响应超时');});
  await first.approve.onclick();
  assert.ok(saved.has('learning-candidate-candidate-1'), 'unknown approval must retain its original decision');
  assert.deepEqual(Array.from(saved.get('learning-candidate-pending-index'), item => item.id), ['candidate-1']);
  assert.equal(first.retry.hidden, false);
  const restored = mount(saved, () => ({question_id:'old-question'}), 'new');
  assert.equal(restored.retry.hidden, false, 'reload must offer recovery');
  assert.equal(restored.card.open, true, 'the pending card must open for recovery');
  await restored.approve.onclick();
  assert.equal(restored.calls.length, 0, 'a changed selection must not replace the pending decision');
  await restored.retry.onclick();
  assert.deepEqual(restored.calls, [{url:'/api/candidates/candidate-1/approve',
    body:{existing_question_id:'old-question'}}]);
  assert.equal(saved.size, 0);
  assert.equal(restored.approve.disabled, true);
  assert.match(restored.output.textContent, /已加入题库/);

  const lostAfterServerSuccess = mount(saved, () => {throw new Error('等待响应超时');});
  await lostAfterServerSuccess.approve.onclick();
  const absent = mount(saved, () => ({question_id:'old-question'}), 'new', false);
  assert.equal(absent.recovery.hidden, false, 'recovery must survive when the decided card disappears');
  assert.equal(absent.candidateSection.open, true);
  const detachedButton = absent.recoveryList.children[0].children.find(item => item.tag === 'button');
  await detachedButton.onclick();
  assert.deepEqual(absent.calls, [{url:'/api/candidates/candidate-1/approve',
    body:{existing_question_id:'old-question'}}]);
  assert.equal(saved.size, 0);

  const rejected = mount(saved, () => {const error = new Error('候选已过期');
    error.definitelyRejected = true; throw error;});
  await rejected.reject.onclick();
  assert.equal(saved.size, 0, 'definite rejection must release the frozen request');
  assert.equal(rejected.retry.hidden, true);
  assert.equal(rejected.reject.disabled, false);

  const lostReject = mount(saved, () => {throw new Error('等待响应超时');});
  await lostReject.reject.onclick();
  const retryReject = mount(saved, () => ({status:'rejected'}));
  await retryReject.retry.onclick();
  assert.deepEqual(retryReject.calls, [{url:'/api/candidates/candidate-1/reject', body:{}}]);
  assert.equal(saved.size, 0);
  console.log('candidate approval and rejection recovery passed');
}

main().catch(error => {console.error(error); process.exitCode = 1;});
