// Run the actual browser request helper in two isolated JS globals sharing storage.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const {randomUUID} = require('node:crypto');
const source = fs.readFileSync(require('node:path').join(__dirname, '../app/static/http.js'), 'utf8');
const alignmentSource = fs.readFileSync(require('node:path').join(__dirname, '../app/plugins/sources/static/alignment.js'), 'utf8');
const materialsSource = fs.readFileSync(require('node:path').join(__dirname, '../app/static/materials.js'), 'utf8');
const practiceSource = fs.readFileSync(require('node:path').join(__dirname, '../app/static/practice.js'), 'utf8');
const interviewEvidenceSource = fs.readFileSync(require('node:path').join(__dirname, '../app/static/interview_evidence.js'), 'utf8');
const interviewSource = fs.readFileSync(require('node:path').join(__dirname, '../app/plugins/knowledge_interview/static/interview.js'), 'utf8');
const backupSource = fs.readFileSync(require('node:path').join(__dirname, '../app/static/backup.js'), 'utf8');
const persisted = new Map();
const localStorage = {
  getItem: key => persisted.get(key) ?? null,
  setItem: (key, value) => persisted.set(key, value),
  removeItem: key => persisted.delete(key),
};
const requests = [];
function tab(name, storage=localStorage) {
  const context = {localStorage:storage, sessionStorage:storage, crypto:{randomUUID}, AbortController, setTimeout, clearTimeout,
    document:{addEventListener() {}},
    fetch(path, options) {
      return new Promise((resolve, reject) => requests.push({name, path, options, resolve, reject}));
    },
  };
  context.window = context;
  vm.createContext(context);
  vm.runInContext(source, context);
  return context;
}

function alignmentTab(calls, {noteValue='frozen note', request, sessionStorage=localStorage}={}) {
  const node = () => ({hidden:false, disabled:false, dataset:{}, textContent:'', children:[],
    append(...items){this.children.push(...items);}, replaceChildren(...items){this.children=[...items];},
    addEventListener(type, handler){this[`on${type}`]=handler;}, after(){}, setAttribute(){}});
  const all = node(), button = node();
  all.dataset.alignSource = ''; all.textContent = '开始对齐更新';
  button.dataset.alignSource = 'source-code'; button.textContent = '重新对齐这个来源';
  const output = node(), note = node(), history = null;
  note.value = noteValue;
  const document = {
    querySelectorAll: selector => selector === '[data-align-source]' ? [all, button] : [],
    querySelector: selector => selector === '#alignment-result' ? output : selector === '#alignment-note' ? note : selector === '#show-alignment-result' ? history : null,
    createElement: () => node(), addEventListener() {},
  };
  const context = {localStorage, sessionStorage, crypto:{randomUUID}, setTimeout:()=>0, clearTimeout(){}, document,
    location:{pathname:'/sources'},
  };
  context.window = context;
  vm.createContext(context); vm.runInContext(source, context);
  context.requestJSON=async (path, options={}) => {
      calls.push({path, method:options.method || 'GET', options});
      if (request) return request(path, options);
      if (options.method === 'POST') throw new Error('Simulated response loss');
      if (path === '/api/source-status') return {sources:[{id:'source-code',question_type:'code',running:false,recoverable:true,sync_status:'recoverable',summary_json:'{}'}]};
      return {status:'recoverable',terminal:false,runs:[]};
    };
  vm.runInContext(alignmentSource, context);
  return {context, all, button, output, note, click:() => button.onclick(), clickAll:() => all.onclick()};
}

async function alignmentRecovery() {
  localStorage.removeItem('learning-alignment-source-code');
  localStorage.removeItem('learning-alignment-all');
  const tabData = new Map();
  const sessionStorage = {getItem:key => tabData.get(key) ?? null,
    setItem:(key,value) => tabData.set(key,value), removeItem:key => tabData.delete(key)};
  const calls = [], first = alignmentTab(calls, {sessionStorage});
  await first.click();
  const pending = first.context.learningStore.get('learning-alignment-source-code');
  assert.ok(pending, 'Lost alignment response must retain the frozen request');
  const reloaded = alignmentTab(calls, {noteValue:'', sessionStorage});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls.filter(call => call.method === 'POST').length, 1,
    'Reload status reads must not dispatch external work');
  assert.ok(calls.some(call => call.path.includes('/api/alignment-requests/')));
  await reloaded.click();
  const posts = calls.filter(call => call.method === 'POST');
  assert.equal(posts.length, 2, 'An empty note after reload must not block recovery');
  assert.equal(posts[1].path, pending.path);
  assert.equal(posts[1].options.headers['Idempotency-Key'], pending.key);
  assert.equal(posts[1].options.body, JSON.stringify(pending.values));
  reloaded.note.value = 'new explanation';
  reloaded.note.oninput();
  await reloaded.click();
  assert.equal(calls.filter(call => call.method === 'POST').at(-1).options.body,
    JSON.stringify(pending.values), 'New explanation must remain separate from the frozen request');
  assert.equal(reloaded.note.value, 'new explanation');
  const draftReload = alignmentTab(calls, {noteValue:'', sessionStorage});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(draftReload.note.value, 'new explanation', 'New draft must survive a refresh');
  assert.match(draftReload.button.textContent, /恢复上次对齐请求/);
  assert.ok(draftReload.output.children.some(item => item.textContent?.includes('frozen note')),
    'The original explanation must be visible for checking');
  assert.equal(alignmentTab([], {noteValue:''}).note.value, '',
    'A separate tab must not inherit an unsubmitted explanation');

  const original = {key:'all-original', path:'/api/sources/align-all', method:'POST',
    values:{change_note:'all frozen'}};
  draftReload.context.learningStore.set('learning-alignment-all', original);
  const states = [];
  const stateTab = alignmentTab(states, {noteValue:'', sessionStorage, request: async (path, options={}) => {
    if (path === '/api/source-status') return {sources:[]};
    if (path.endsWith('/all-original')) return {status:'complete', terminal:true};
    if (path.includes('/api/alignment-requests/')) return {status:'recoverable', terminal:false};
    throw new Error(`Unexpected request: ${path} ${options.method}`);
  }});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(stateTab.context.learningStore.get('learning-alignment-all'), null,
    'Terminal all-source request must clear only its own slot');
  assert.equal(stateTab.context.learningStore.get('learning-alignment-source-code').key, pending.key);
  assert.equal(states.filter(call => call.method === 'POST').length, 0);

  const runningCalls = [];
  const runningTab = alignmentTab(runningCalls, {sessionStorage, request: async (path, options={}) => {
    if (path === '/api/source-status') return {sources:[]};
    if (path.includes('/api/alignment-requests/')) return {status:'running', terminal:false};
    if (options.method === 'POST') {const error = new Error('Rejected'); error.definitelyRejected=true; throw error;}
  }});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(runningCalls.filter(call => call.method === 'POST').length, 0,
    'Running status must remain a read-only check');
  await runningTab.click();
  assert.equal(runningTab.context.learningStore.get('learning-alignment-source-code'), null,
    'Definite rejection must release only the matching request');
  assert.equal(runningTab.note.value, 'new explanation');

  runningTab.context.learningStore.set('learning-alignment-source-code', pending);

  const unsent = {key:'unsent-original', path:'/api/sources/align-all', method:'POST',
    values:{change_note:'queued before restart'}};
  stateTab.context.learningStore.set('learning-alignment-all', unsent);
  const unsentCalls = [];
  const unsentTab = alignmentTab(unsentCalls, {noteValue:'new note', sessionStorage, request: async (path, options={}) => {
    if (path === '/api/source-status') return {sources:[]};
    if (path.includes('/api/alignment-requests/')) {const error = new Error('Not dispatched'); error.status=404; throw error;}
    if (options.method === 'POST') return {status:'running', terminal:false};
    throw new Error(`Unexpected request: ${path}`);
  }});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(unsentCalls.filter(call => call.method === 'POST').length, 0);
  await unsentTab.clickAll();
  const replay = unsentCalls.find(call => call.method === 'POST');
  assert.equal(replay.options.headers['Idempotency-Key'], unsent.key);
  assert.equal(replay.options.body, JSON.stringify(unsent.values));
  assert.equal(unsentTab.note.value, 'new explanation');

  const lateCalls = [];
  let finishOldStatus;
  const late = alignmentTab(lateCalls, {sessionStorage, request: async path => {
    if (path === '/api/source-status') return {sources:[]};
    if (path.endsWith('/unsent-original')) return new Promise(resolve => {finishOldStatus=resolve;});
    return {status:'running', terminal:false};
  }});
  await new Promise(resolve => setImmediate(resolve));
  const newer = {...unsent, key:'newer-all'};
  late.context.learningStore.set('learning-alignment-all', newer);
  finishOldStatus({status:'complete', terminal:true});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(late.context.learningStore.get('learning-alignment-all').key, newer.key,
    'Late terminal status must not clear a newer all-source request');
  localStorage.removeItem('learning-alignment-source-code');
  localStorage.removeItem('learning-alignment-all');
  localStorage.removeItem('learning-alignment-note');
}

function renderPendingTableImage() {
  const node = tag => ({tag, childNodes:[], textContent:'', className:'', append(...items){this.childNodes.push(...items);},
    replaceChildren(...items){this.childNodes=[...items];}, setAttribute(){}});
  const context = {document:{createElement:node}};
  context.window = context;
  vm.createContext(context); vm.runInContext(materialsSource, context);
  const target = node('target');
  const table = {kind:'table', block_id:'table', status:'complete', attachments:[
    {kind:'media', block_id:'image', status:'pending'},
  ], structure:{rows:1, columns:1, cells:[{row:0, column:0, content:[
    {kind:'media', block_id:'image'},
  ]}]}};
  context.learningMaterials.render(target, [table, {kind:'ordered_content', nodes:[
    {kind:'table', block_id:'table'},
  ]}], blockId => `/material/${blockId}`);
  const text = item => [item.textContent, ...item.childNodes.flatMap(text)].filter(Boolean);
  return text(target);
}
function materialLoadFailure() {
  let notice, retries = 0;
  const node = tag => ({tag, textContent:'', children:[], removed:false,
    append(...items) { this.children.push(...items); },
    setAttribute(name, value) { this[name] = value; },
    addEventListener(type, handler) { this[`on${type}`] = handler; },
    remove() { this.removed = true; }});
  const context = {document:{createElement:node}};
  context.window = context;
  vm.createContext(context); vm.runInContext(materialsSource, context);
  const target = node('div'); target.after = value => { notice = value; };
  context.learningMaterials.showLoadFailure(target, () => { retries++; });
  assert.equal(notice.role, 'status');
  assert.match(notice.children[0].textContent, /文字预览可能不完整/);
  assert.equal(notice.children[1].textContent, '重新读取题干素材');
  notice.children[1].onclick();
  assert.equal(retries, 1);
  assert.equal(notice.removed, true);
}
function imageLoadFailure() {
  const node = tag => ({tag, childNodes:[], textContent:'',
    append(...items) { for (const item of items) { item.parent = this; this.childNodes.push(item); } },
    replaceChildren(...items) { this.childNodes = []; this.append(...items); },
    replaceWith(item) { const siblings = this.parent.childNodes; siblings[siblings.indexOf(this)] = item; item.parent = this.parent; },
    setAttribute(){}, addEventListener(type, handler) { this[`on${type}`] = handler; }});
  const context = {document:{createElement:node}};
  context.window = context;
  vm.createContext(context); vm.runInContext(materialsSource, context);
  const target = node('div');
  context.learningMaterials.render(target, [
    {kind:'media', block_id:'image', status:'complete'},
    {kind:'ordered_content', nodes:[{kind:'media', block_id:'image'}]},
  ], () => '/synthetic-image');
  const image = target.childNodes[0];
  assert.equal(typeof image.onerror, 'function', 'A failed image must not leave an unexplained broken icon');
  image.onerror();
  const notice = target.childNodes[0];
  assert.match(notice.childNodes[0].textContent, /图片读取失败/);
  notice.childNodes[1].onclick();
  assert.equal(target.childNodes[0].tag, 'img');
  assert.equal(target.childNodes[0].src, '/synthetic-image?retry=1');
  const legacy=node('div');
  const shown=context.learningMaterials.render(legacy, [
    {block_id:'legacy-image', path:'legacy.bin', status:'complete'},
  ], () => '/legacy-image', 'Legacy reference');
  assert.equal(shown, true, 'A path-only historical image must render in all reference views');
  assert.equal(legacy.childNodes[0].tag, 'img');
  const legacySheet=node('div');
  assert.equal(context.learningMaterials.render(legacySheet, [{kind:'sheet', block_id:'sheet',
    status:'complete', structure:{rows:1, columns:1, cells:[['cell value']]}}],
  () => '/legacy-sheet', 'Legacy table'), true);
  assert.equal(legacySheet.childNodes[0].childNodes[0].tag, 'table');
}
async function interviewMaterialRetry() {
  let attempts = 0, rendered = 0, retryPrompt;
  const node = () => ({dataset:{}, textContent:'', querySelectorAll:() => [],
    addEventListener(){}, append(){}, replaceChildren(){}});
  const root = node(); root.dataset = {sessionId:'synthetic', sessionStatus:'ended',
    questionId:'question', questionVersion:'frozen-version'};
  const question = node(); question.textContent = 'Frozen main question';
  const elements = new Map([['[data-session-id]',root], ['[data-main-question]',question]]);
  const store = {get:() => null, set(){}, remove(){}};
  const context = {document:{querySelector:selector => {
    if (!elements.has(selector)) elements.set(selector, node());
    return elements.get(selector);
  }, querySelectorAll:() => [], addEventListener(){}, createElement:node},
  sessionStorage:{getItem:() => null}, learningStore:store, tabLearningStore:store,
  bindDraft:() => ({clear(){}}), clearTimeout, setTimeout,
  requestJSON:async path => {
    assert.match(path, /question\/versions\/frozen-version\/prompt-materials$/);
    attempts++;
    if (attempts === 1) throw new Error('synthetic network loss');
    return {materials:[]};
  },
  learningMaterials:{render:() => {rendered++;}, showLoadFailure:(target, retry) => {retryPrompt=retry;}}};
  context.window = context;
  vm.createContext(context); vm.runInContext(interviewEvidenceSource, context); vm.runInContext(interviewSource, context);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(typeof retryPrompt, 'function', 'Interview must expose a frozen prompt retry');
  retryPrompt();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(attempts, 2);
  assert.equal(rendered, 1);
}
async function interviewHistoricalCitation(referenceState='text_only') {
  const node = tag => ({tag, dataset:{}, childNodes:[], textContent:'', hidden:false,
    addEventListener(type, handler) { this[`on${type}`]=handler; },
    append(...items) { this.childNodes.push(...items); },
    replaceChildren(...items) { this.childNodes=[...items]; },
    querySelectorAll:() => [], querySelector:() => null});
  const root=node('div'); root.dataset={sessionId:'synthetic', sessionStatus:'ended',
    questionId:'question', questionVersion:'version'};
  const question=node('div'), content=node('div');
  const elements=new Map([['[data-session-id]',root], ['[data-main-question]',question],
    ['#interview-reference-content',content]]);
  const store={get:()=>null, set(){}, remove(){}};
  const calls=[];
  const requestJSON=async path=>{ calls.push(path); return path.endsWith('/prompt-materials') ? {materials:[]} : {
    available:true, question:'Synthetic question', reference_text:'Synthetic reference', materials:[],
    reference_state:referenceState, can_generate:false,
    message:referenceState==='materials_only' ? '仅有参考素材' : referenceState==='incomplete' ? '参考素材存在缺口' : '',
    gaps:referenceState==='incomplete' ? ['Synthetic archive gap'] : [],
    reference_correction:{content:'Synthetic correction',
      sources:['javascript:alert(1)','https://example.test/evidence']},
  }; };
  const context={document:{querySelector:selector=>{
    if (!elements.has(selector)) elements.set(selector,node('div'));
    return elements.get(selector);
  }, querySelectorAll:()=>[], createElement:node, addEventListener(){}},
  sessionStorage:{getItem:()=>null}, learningStore:store, tabLearningStore:store,
  bindDraft:()=>({clear(){}}), clearTimeout, setTimeout, URL,
  requestJSON,
  learningMaterials:{render:()=>false, showLoadFailure(){}}, renderModelText(){}};
  context.window=context;
  vm.createContext(context); vm.runInContext(source, context);
  context.learningStore=store; context.tabLearningStore=store; context.bindDraft=()=>({clear(){}}); context.requestJSON=requestJSON;
  vm.runInContext(interviewEvidenceSource, context); vm.runInContext(interviewSource, context);
  root.onclick({target:{closest:()=>({dataset:{referenceTurn:''}})}});
  await new Promise(resolve=>setImmediate(resolve));
  const links=content.childNodes.filter(item=>item.tag==='a');
  assert.equal(links.length,referenceState==='incomplete' ? 2 : 1,'Interview must not link unsafe historical citations');
  assert.ok(links.some(link=>link.href==='https://example.test/evidence'));
  assert.equal(content.childNodes.filter(item=>item.tag==='span').length,1);
  assert.ok(!content.childNodes.some(item=>item.textContent==='为这道旧题补充参考答案'));
  if (referenceState==='materials_only') assert.match(elements.get('#interview-reference-status').textContent,/仅有参考素材/);
  if (referenceState==='incomplete') {
    const retry=content.childNodes.find(item=>item.textContent==='重新读取这道题的参考素材');
    assert.ok(retry,'Material gaps need an explicit same-question read retry');
    await retry.onclick();
  }
  assert.ok(calls.every(path=>!path.endsWith('/generate')),'Viewing existing material cannot generate an answer');
}
async function legacyReferenceImageFailure() {
  const calls=[];
  const node = tag => ({tag, childNodes:[], textContent:'', hidden:false, dataset:{}, style:{},
    append(...items) { for (const item of items) {item.parent = this; this.childNodes.push(item);} },
    replaceChildren(...items) {this.childNodes = []; this.append(...items);},
    replaceWith(item) {const siblings=this.parent.childNodes; siblings[siblings.indexOf(this)]=item; item.parent=this.parent;},
    addEventListener(type, handler) {this[`on${type}`]=handler;},
    setAttribute(){}, after(){}, before(){}, querySelector(){return null;}});
  const card=node('div'); card.dataset={taskId:'legacy-reference', questionId:'question',
    questionVersion:'version', taskStatus:'completed', questionType:'theory', variant:'false'};
  const show=node('button'), reference=node('div'), media=node('div'), referencePanel=node('section');
  const historyPanel=node('section'), historyBody=node('div'), historyDate=node('div');
  const notes=node('button'), savedNote=node('p');
  notes.dataset.attemptId='saved-attempt'; show.dataset.recordId='saved-attempt';
  historyPanel.hidden=true; referencePanel.hidden=true; savedNote.hidden=true;
  const elements = {'[data-task-id]':card, '#question-content':node('div'), '#result':node('p'),
    '#show-reference':show, '#reference-text':reference, '#reference-media':media, '#reference':referencePanel,
    '#practice-saved-answer':historyPanel, '#practice-saved-body':historyBody, '#practice-saved-date':historyDate,
    '#show-saved':notes, '#saved-note':savedNote};
  const context={document:{querySelector:selector=>elements[selector] || null,
    querySelectorAll:()=>[], createElement:node, addEventListener(){}},
    localStorage, sessionStorage:localStorage, crypto:{randomUUID}, AbortController, setTimeout, clearTimeout, URL, URLSearchParams,
    location:{pathname:'/practice/legacy-reference'}, renderModelText(){}};
  context.window=context;
  vm.createContext(context); vm.runInContext(source, context); vm.runInContext(materialsSource, context);
  context.requestJSON=async (path, options) => {
    calls.push(path);
    if (path.includes('/saved-answer')) {
      assert.match(path, /attempt_id=saved-attempt&note_only=true/);
      return {note:'my note'};
    }
    if (path.endsWith('/expose-answer')) {
      const data=JSON.parse(options.body);
      assert.equal(data.include_saved,true);
      assert.equal(data.record_id,'saved-attempt');
    }
    return path.endsWith('/expose-answer') ? {
      materials:[{block_id:'legacy-image', path:'legacy.bin', status:'complete'}], reference_text:'legacy reference',
      reference_correction:{content:'A frozen correction',
        sources:['javascript:alert(1)', 'https://user@example.test/private', 'https://example.test/evidence']},
      saved_record:{answer_text:'my answer', activity_date:'2026-11-14', evaluations:[]}
    } : {materials:[]};
  };
  vm.runInContext(practiceSource, context);
  assert.equal(calls.some(path => path.endsWith('/expose-answer')), false);
  await notes.onclick();
  assert.equal(savedNote.textContent,'my note');
  assert.equal(historyPanel.hidden,true);
  assert.equal(referencePanel.hidden,true);
  await show.onclick();
  assert.equal(calls.filter(path => path.endsWith('/expose-answer')).length, 1);
  assert.equal(referencePanel.hidden, false);
  assert.equal(historyPanel.hidden,false);
  assert.equal(historyBody.textContent,'my answer');
  const correction=media.childNodes[0];
  const links=correction.childNodes.filter(item=>item.tag==='a');
  assert.equal(links.length, 1, 'Only safe historical citations may become clickable links');
  assert.equal(links[0].href, 'https://example.test/evidence');
  assert.equal(correction.childNodes.filter(item=>item.tag==='span').length, 2,
    'Unsafe historical citations need a non-clickable edit prompt');
  const image=reference.childNodes[0];
  assert.equal(typeof image.onerror, 'function', 'Legacy reference images need a visible failure path');
  image.onerror();
  assert.match(reference.childNodes[0].childNodes[0].textContent, /图片读取失败/);
  reference.childNodes[0].childNodes[1].onclick();
  assert.equal(reference.childNodes[0].src, '/api/tasks/legacy-reference/materials/legacy-image?retry=1');
}
async function practiceChoice(kind) {
  const calls = [], listeners = {};
  let choice = null, reloads = 0, promptFailure = true, retryPrompt;
  const node = () => ({value:'', dataset:{}, hidden:false, disabled:false, textContent:'',
    addEventListener(type, handler) { this[`on${type}`] = handler; },
    after(){}, append(){}, before(){}, setAttribute(){}, querySelector(){return null;}});
  const card = node(); card.dataset = {taskId:`choice-${kind}`, questionId:'question',
    questionVersion:'version', taskStatus:'in_progress', questionType:kind, variant:'false'};
  const result = node(), question = node(), note = node(), level = node(), button = node();
  const conflict = node(); conflict.dataset.reviewRoundId = 'observed-round';
  conflict.querySelector = () => choice ? {value:choice} : null;
  note.value = 'A draft worth keeping'; level.value = 'unknown';
  button.dataset.codeResult = 'cannot_solve';
  const selectors = {'[data-task-id]':card, '#result':result, '#question-content':question,
    '#answer,#note':note, '#note':note, '#mastery-level':level, '#review-basis-choice':conflict,
    '#submit-unable':kind === 'theory' ? button : null};
  const document = {querySelector: selector => selectors[selector] || null,
    querySelectorAll: selector => selector === '[data-code-result]' && kind === 'code' ? [button] :
      selector === '[data-code-result],#submit-theory' ? [button] : [],
    createElement:node, addEventListener(){}};
  const location = {pathname:'/practice/choice', reload(){reloads++;}};
  const context = {document, location, localStorage, sessionStorage:localStorage,
    crypto:{randomUUID}, AbortController, setTimeout, clearTimeout,
    learningMaterials:{render(){}, showLoadFailure:(target, retry) => {retryPrompt = retry;}}, renderModelText(){}};
  context.window = context;
  vm.createContext(context); vm.runInContext(source, context);
  context.requestJSON = async (path, options={}) => {
    calls.push({path, options});
    if (path.includes('prompt-materials') && promptFailure) {
      promptFailure = false;
      throw new Error('Prompt materials temporarily unavailable');
    }
    return path.includes('prompt-materials') ? {materials:[]} : {task_completed:true};
  };
  vm.runInContext(practiceSource, context);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(typeof retryPrompt, 'function', 'Practice must expose a frozen prompt retry');
  retryPrompt();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls.filter(call => call.path.includes('prompt-materials')).length, 2);
  const click = () => button.onclick();
  click();
  assert.match(result.textContent, /请先选择/);
  assert.equal(calls.filter(call => call.options.method === 'POST').length, 0,
    'Canceling a review choice must not submit');
  choice = 'keep_existing'; click();
  await new Promise(resolve => setImmediate(resolve));
  const submit = calls.find(call => call.path.endsWith(kind === 'code' ? '/code-submit' : '/unable-submit'));
  assert.ok(submit, `No ${kind} submit after choosing a review basis`);
  assert.equal(JSON.parse(submit.options.body).review_choice, 'keep_existing');
  assert.equal(JSON.parse(submit.options.body).expected_review_round_id, 'observed-round');
  assert.equal(JSON.parse(submit.options.body).note, 'A draft worth keeping');
  assert.equal(reloads, 1);
}
async function personalNotesRecovery(kind='theory') {
  for(const key of ['learning-submit-note-recovery','learning-draft-note-recovery',
    'learning-note-draft-note-recovery','learning-code-answer-draft-note-recovery']) localStorage.removeItem(key);
  const nodes = () => ({value:'', hidden:false, disabled:false, dataset:{}, textContent:'', children:[],
    addEventListener(type, handler){this[`on${type}`]=handler;}, after(){}, before(){}, setAttribute(){},
    append(...children){this.children.push(...children);}});
  const calls=[];
  const card=nodes(); card.dataset={taskId:'note-recovery',questionId:'q',questionVersion:'v',
    taskStatus:'in_progress',questionType:kind};
  const answer=nodes(), note=nodes(), result=nodes(), submit=nodes(), question=nodes();
  const elements={'[data-task-id]':card,'#answer':answer,'#note':note,'#answer,#note':answer,
    '#result':result,'#submit-theory':kind==='theory' ? submit : null,'#question-content':question};
  submit.dataset.codeResult='can_solve';
  const document={querySelector:s=>elements[s] || null,
    querySelectorAll:s=>s==='[data-code-result]' && kind==='code' ? [submit] : [],createElement:nodes,addEventListener(){}};
  let reloads=0;
  const context={document,localStorage,sessionStorage:localStorage,crypto:{randomUUID},AbortController,
    setTimeout,clearTimeout,location:{reload(){reloads++;}},
    learningMaterials:{render(){},showLoadFailure(){}},renderModelText(){}};
  context.window=context;vm.createContext(context);vm.runInContext(source,context);
  context.requestJSON=async (path,options={})=>{
    calls.push({path,options});
    if(path.endsWith(`/${kind}-submit`) && calls.filter(c=>c.path.endsWith(`/${kind}-submit`)).length===1)
      throw new Error('Saved on server, response lost');
    return {materials:[]};
  };
  vm.runInContext(practiceSource,context);
  answer.value='Independent answer'; answer.oninput();note.value='Original reason';note.oninput();
  submit.onclick();await new Promise(resolve=>setImmediate(resolve));
  const pending=context.learningStore.get('learning-submit-note-recovery');
  assert.equal(pending.values.note,'Original reason');
  answer.value='New answer draft';answer.oninput();note.value='New note draft';note.oninput();
  const retry=result.children.find(node=>node.textContent==='重试上次提交');
  assert.ok(retry);await retry.onclick();
  const writes=calls.filter(c=>c.path.endsWith(`/${kind}-submit`));
  assert.equal(JSON.parse(writes[0].options.body).answer_text,kind==='code' ? undefined : 'Independent answer');
  assert.equal(writes[0].options.body,writes[1].options.body);
  assert.equal(writes[0].options.headers['Idempotency-Key'],writes[1].options.headers['Idempotency-Key']);
  assert.equal(context.learningStore.get(kind==='code' ? 'learning-code-answer-draft-note-recovery' : 'learning-draft-note-recovery'),'New answer draft');
  assert.equal(context.learningStore.get(kind==='code' ? 'learning-draft-note-recovery' : 'learning-note-draft-note-recovery'),'New note draft');
  assert.equal(reloads,1);
  const key='learning-note-draft-shared';
  context.learningStore.set(key,'Old tab note');
  const firstInput=nodes(), otherInput=nodes();
  const firstDraft=context.bindDraft(firstInput,key);
  context.bindDraft(otherInput,key);
  otherInput.value='Other tab newer note';otherInput.oninput();
  firstDraft.clear('Old tab note');
  assert.equal(context.learningStore.get(key),'Other tab newer note',
    'An old successful submission must not erase another tab’s newer note');
  context.learningStore.remove('learning-draft-note-recovery');
  context.learningStore.remove('learning-note-draft-note-recovery');
  context.learningStore.remove('learning-code-answer-draft-note-recovery');
  context.learningStore.set('learning-submit-note-recovery', {path:`/api/tasks/note-recovery/${kind==='code' ? 'code' : 'unable'}-submit`,
    values:kind==='code' ? {code_self_result:'can_solve',note:'Old code note'} :
      {mastery_level:'unknown',note:'Reason only, no answer'},key:'frozen-unable-key'});
  answer.value='';note.value='';
  const recovered={document,localStorage,sessionStorage:{getItem:()=>null,removeItem(){}},
    crypto:{randomUUID},AbortController,setTimeout,clearTimeout,location:context.location,
    learningMaterials:context.learningMaterials,renderModelText(){}};
  recovered.window=recovered;vm.createContext(recovered);vm.runInContext(source,recovered);
  recovered.requestJSON=async()=>({materials:[]});
  vm.runInContext(practiceSource,recovered);
  assert.equal(answer.value,'','A legacy note-only submission must not become an answer');
  assert.equal(note.value,kind==='code' ? 'Old code note' : 'Reason only, no answer');
  if(kind==='theory') {
    answer.value='New answer after an uncertain unable submission';answer.oninput();
    submit.onclick();await new Promise(resolve=>setImmediate(resolve));
    const retry=result.children.filter(node=>node.textContent==='重试上次提交').at(-1);
    await retry.onclick();
    assert.equal(recovered.learningStore.get('learning-draft-note-recovery'),answer.value,
      'Recovering an older unable request through Save answer must keep the new answer draft');
  }
  if(kind==='code') {
    context.learningStore.set('learning-draft-note-recovery','Legacy browser code note');
    const legacy={...recovered};legacy.window=legacy;vm.createContext(legacy);vm.runInContext(source,legacy);
    vm.runInContext(practiceSource,legacy);
    assert.equal(note.value,'Legacy browser code note');
    assert.equal(answer.value,'','A legacy code-note draft must remain a note after upgrade');
  }
}
async function backupCapacityError() {
  localStorage.removeItem('learning-export-request');
  const status = {textContent:''}, download = {disabled:false}, verify = {disabled:false};
  const document = {querySelector: selector => ({'#backup-status':status,
    '#download-backup':download, '#verify-backup':verify})[selector], addEventListener(){}};
  const context = {document, localStorage, sessionStorage:localStorage, crypto:{randomUUID},
    AbortController, setTimeout, clearTimeout,
    fetch:async () => ({ok:false, status:409, text:async () => JSON.stringify({
      detail:'备份文件数量超过上限 10000 项（含数据库和清单）；请检查附件数量。'} )})};
  context.window = context;
  vm.createContext(context); vm.runInContext(source, context); vm.runInContext(backupSource, context);
  await download.onclick();
  assert.match(status.textContent, /备份文件数量超过上限.*请检查附件数量/);
  assert.equal(download.disabled, false);
  assert.equal(verify.disabled, false);
  assert.equal(context.learningStore.get('learning-export-request'), null);
}
async function backupResponseLossRecovery() {
  const storageKey = 'learning-export-request';
  localStorage.removeItem(storageKey);
  const calls = [];
  let responseLost = true;
  const open = () => {
    const status = {textContent:''}, download = {disabled:false, textContent:'下载学习备份'};
    const verify = {disabled:false};
    const body = {dataset:{localDate:'2026-09-29'}, append(){}};
    const document = {body, addEventListener(){}, createElement:()=>({click(){}, remove(){}}),
      querySelector: selector => ({'#backup-status':status,
        '#download-backup':download, '#verify-backup':verify})[selector]};
    const context = {document, localStorage, sessionStorage:localStorage, crypto:{randomUUID},
      AbortController, setTimeout:()=>0, clearTimeout(){},
      URL:{createObjectURL:()=> 'blob:test', revokeObjectURL(){}}, fetch(){}};
    context.window = context;
    vm.createContext(context); vm.runInContext(source, context);
    context.requestBlob = async (path, options) => {
      calls.push({path, options});
      if (responseLost) { responseLost = false; throw new Error('Lost backup response'); }
      return {};
    };
    vm.runInContext(backupSource, context);
    return {context, download, status};
  };
  const first = open();
  await first.download.onclick();
  const pending = first.context.learningStore.get(storageKey);
  assert.ok(pending, 'Lost backup response must retain its request key');
  assert.equal(first.download.textContent, '恢复上次备份下载');
  const reloaded = open();
  await reloaded.download.onclick();
  assert.equal(calls.length, 2);
  assert.equal(calls[0].options.headers['Idempotency-Key'], pending.key);
  assert.equal(calls[1].options.headers['Idempotency-Key'], pending.key);
  assert.equal(reloaded.context.learningStore.get(storageKey), null);
  assert.equal(reloaded.download.textContent, '下载学习备份');
  await reloaded.download.onclick();
  assert.notEqual(calls[2].options.headers['Idempotency-Key'], pending.key);
}
async function masteryRecovery(failureMode) {
  const taskId = `mastery-${randomUUID()}`, persisted = new Map(), tabValues = new Map();
  const storage = map => ({getItem:key => map.get(key) ?? null,
    setItem:(key,value) => map.set(key,value), removeItem:key => map.delete(key)});
  const shared = storage(persisted), session = storage(tabValues);
  const server = {id:'mastery-original', level:'unknown', writes:0, history:new Map()};
  const calls = [];
  let nextFailure = failureMode;
  async function request(path, options={}) {
    if (!path.endsWith('/mastery')) return {materials:[]};
    calls.push({path, options});
    const key = options.headers['Idempotency-Key'], values = JSON.parse(options.body);
    if (server.history.has(key)) return server.history.get(key);
    if (nextFailure === 'reject') {
      nextFailure = null;
      const error = new Error('Invalid choice'); error.status = 422; error.definitelyRejected = true;
      throw error;
    }
    if (nextFailure === 'stale') {
      nextFailure = null; server.id = 'mastery-other-tab'; server.level = 'partial'; server.writes = 1;
      const error = new Error('Stale choice'); error.status = 409; error.definitelyRejected = true;
      throw error;
    }
    if (values.expected_mastery_id !== server.id) {
      const error = new Error('Stale choice'); error.status = 409; error.definitelyRejected = true;
      throw error;
    }
    if (nextFailure === 'before-write') { nextFailure = null; throw new Error('Response timed out'); }
    server.id = `mastery-${++server.writes}`; server.level = values.mastery_level;
    const result = {mastery_id:server.id, mastery_level:server.level};
    server.history.set(key, result);
    if (nextFailure === 'after-write') { nextFailure = null; throw new Error('Response lost'); }
    return result;
  }
  function mount() {
    const node = () => ({disabled:false, hidden:false, textContent:'', dataset:{},
      addEventListener(type, handler) { this[`on${type}`] = handler; }, after(){}, append(){}, before(){}});
    const card = node(), result = node(), question = node(), button = node(), select = node(), status = node();
    card.dataset = {taskId, questionId:'question', questionVersion:'version', taskStatus:'completed',
      questionType:'theory', variant:'false'};
    select.value = server.level; select.dataset.currentId = server.id;
    const document = {querySelector: selector => ({'[data-task-id]':card, '#result':result,
      '#question-content':question, '#save-mastery':button, '#mastery-edit':select,
      '#mastery-status':status})[selector] || null,
      querySelectorAll:() => [], addEventListener(){}, createElement:node};
    let reloads = 0;
    const context = {document, localStorage:shared, sessionStorage:session, crypto:{randomUUID},
      AbortController, setTimeout, clearTimeout, location:{pathname:`/practice/${taskId}`, reload(){reloads++;}},
      learningMaterials:{render(){}}, renderModelText(){}};
    context.window = context;
    vm.createContext(context); vm.runInContext(source, context);
    context.requestJSON = request;
    vm.runInContext(practiceSource, context);
    return {button, select, result, status, context, reloads:() => reloads};
  }
  const first = mount();
  first.select.value = 'vague'; first.select.onchange?.();
  await first.button.onclick();
  const storageKey = `learning-mastery-${taskId}`;
  if (failureMode === 'reject') {
    assert.equal(first.context.learningStore.get(storageKey), null);
    first.select.value = 'partial'; first.select.onchange?.();
    await first.button.onclick();
    assert.equal(server.level, 'partial');
    return;
  }
  if (failureMode === 'stale') {
    assert.equal(first.context.learningStore.get(storageKey), null);
    assert.equal(first.reloads(), 1, 'A stale version must refresh to get the new server ID');
    const refreshed = mount();
    assert.equal(refreshed.select.value, 'partial', 'Legacy vague choice displays as the editable not-yet-proficient level');
    refreshed.select.value = 'unknown'; refreshed.select.onchange?.();
    await refreshed.button.onclick();
    assert.equal(server.level, 'unknown');
    return;
  }
  const pending = first.context.learningStore.get(storageKey);
  assert.ok(pending, 'Unknown mastery outcome must keep its original request');
  first.select.value = 'partial'; first.select.onchange?.();
  const refreshed = mount();
  assert.match(refreshed.button.textContent, /恢复上次掌握程度保存/);
  assert.match(refreshed.status.textContent, /当前新选择暂不提交/);
  assert.equal(refreshed.select.value, 'partial', 'New choice must survive refresh as an unsubmitted draft');
  const beforeRetry = calls.length;
  await refreshed.button.onclick();
  assert.equal(calls.length, beforeRetry + 1, 'Recovery must send the frozen request');
  const retry = calls.at(-1);
  assert.equal(retry.path, pending.path);
  assert.equal(retry.options.method, pending.method);
  assert.equal(retry.options.headers['Idempotency-Key'], pending.key);
  assert.equal(retry.options.body, JSON.stringify(pending.values));
  assert.equal(server.writes, 1, 'Recovery must adopt at most one write');
  assert.equal(refreshed.context.learningStore.get(storageKey), null);
  const afterRecovery = mount();
  assert.equal(afterRecovery.select.value, 'partial', 'Recovery must retain the newer choice');
  await afterRecovery.button.onclick();
  assert.equal(server.level, 'partial');
  assert.equal(server.writes, 2);
}
const success = (index, id) => requests[index].resolve({ok:true, status:200, text:async () => JSON.stringify({id})});
async function main() {
  const a = tab('A'), b = tab('B'), key = 'learning-free-batch-code', path = '/api/free-practice/batches';
  const first = a.savedRequest(key, path, {count:1});
  const firstKey = JSON.parse(localStorage.getItem(key)).key;
  const recoveredInB = b.savedRequest(key, path, {count:1});
  assert.equal(requests[1].options.headers['Idempotency-Key'], firstKey);
  success(0, 'first-batch');
  await first;
  const next = a.savedRequest(key, path, {count:2});
  const nextKey = JSON.parse(localStorage.getItem(key)).key;
  success(1, 'first-batch');
  await recoveredInB;
  const keyAfterOlderResponse = localStorage.getItem(key);
  requests[2].reject(new Error('Simulated response lost after server acceptance'));
  const unknown = await next.catch(error => error);
  const reloaded = tab('A reloaded');
  const output = {
    oldAndNewKeysDiffer:firstKey !== nextKey,
    newerRequestWasPersisted: Boolean(nextKey),
    newerKeyStillPersistedAfterOldResponse: Boolean(keyAfterOlderResponse),
    newerFailureStillUnknown:Boolean(unknown.pending),
    reloadedTabCanRecover: Boolean(reloaded.learningStore.get(key)),
  };
  b.learningStore.set('deleted-elsewhere', 'stale memory');
  a.learningStore.remove('deleted-elsewhere');
  assert.equal(b.learningStore.get('deleted-elsewhere'), null, 'Successful reads must respect another tab deletion');
  const unavailable = {
    getItem() { return null; },
    setItem() { throw new Error('QuotaExceededError'); },
    removeItem() { throw new Error('Storage disabled'); }
  };
  const restricted = tab('Restricted', unavailable);
  for (const store of [restricted.learningStore, restricted.tabLearningStore]) {
    store.set('draft', 'Keep this in memory');
    assert.equal(store.get('draft'), 'Keep this in memory');
    assert.equal(store.available, false);
    store.remove('draft');
    assert.equal(store.get('draft'), null);
  }
  // Late terminal rejection also cannot remove a newer pending request.
  const c = tab('C'), d = tab('D'), other = 'late-rejection';
  const oldRequest = c.savedRequest(other, path, {count:1});
  const delayed = d.savedRequest(other, path, {count:1}).catch(error=>error);
  success(3, 'old-result'); await oldRequest;
  const fresh = c.savedRequest(other, path, {count:2}).catch(error=>error);
  const freshKey = c.learningStore.get(other).key;
  requests[4].resolve({ok:false,status:409,text:async()=>JSON.stringify({detail:'Rejected',request_state:'failed'})});
  await delayed;
  assert.equal(c.learningStore.get(other).key, freshKey);
  requests[5].reject(new Error('Unknown network outcome')); await fresh;
  await alignmentRecovery();
  assert.ok(renderPendingTableImage().includes('表格内图片未完整归档'),
    'An incomplete image inside a table must render an explicit material gap');
  materialLoadFailure();
  imageLoadFailure();
  await interviewMaterialRetry();
  await interviewHistoricalCitation();
  await interviewHistoricalCitation('materials_only');
  await interviewHistoricalCitation('incomplete');
  await legacyReferenceImageFailure();
  await practiceChoice('code');
  await practiceChoice('theory');
  await personalNotesRecovery();
  await personalNotesRecovery('code');
  await backupCapacityError();
  await backupResponseLossRecovery();
  await masteryRecovery('after-write');
  await masteryRecovery('before-write');
  await masteryRecovery('reject');
  await masteryRecovery('stale');
  console.log(JSON.stringify({...output, quotaFallback:true, lateRejectionPreservesNewer:true,
    alignmentReadOnlyRecovery:true, nestedMaterialGap:true, backupCapacityVisible:true,
    backupResponseLossRecovery:true,
    masteryRecovery:true}, null, 2));
  assert.equal(output.reloadedTabCanRecover, true, 'Older tab response erased newer unknown request recovery');
}
main().catch(error => {console.error(error); process.exitCode = 1;});
