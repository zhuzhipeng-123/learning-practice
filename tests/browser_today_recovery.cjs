const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {randomUUID} = require('node:crypto');

const http = fs.readFileSync(path.join(__dirname, '../app/static/http.js'), 'utf8');
const today = fs.readFileSync(path.join(__dirname, '../app/plugins/today/static/today.js'), 'utf8');
const settle = () => new Promise(resolve => setImmediate(resolve));

function node(id, value='') {
  let content = '';
  return {id, value, hidden:false, disabled:false, checked:false, children:[], dataset:{},
    get textContent(){return content;}, set textContent(text){content=String(text);this.children=[];},
    addEventListener(type, handler){this[`on${type}`]=handler;},
    append(...children){this.children.push(...children);}, checkValidity(){return true;},
    querySelector(selector){return selector==='button' ? this.children.find(child=>child.id==='button') ?? null : null;},
    replaceWith(replacement){this.onreplace?.(replacement);}};
}

function mount(mode) {
  const persisted = new Map(), storage = {getItem:key=>persisted.get(key) ?? null,
    setItem:(key,value)=>persisted.set(key,value), removeItem:key=>persisted.delete(key)};
  const server = {writes:0, currentReads:0, taskStatus:'pending', requests:[], requestResults:new Map(), batch:{batch_key:'prior',
    plan_id:'plan', code_target:1, theory_target:1, theory_scope:['doc-one']}};
  const code=node('code-target','2'), theory=node('theory-target','3'), oldPercent=node('old-percent','40');
  const one=node('doc-one'), two=node('doc-two');
  one.type=two.type='checkbox'; one.dataset.moduleId='doc-one'; two.dataset.moduleId='doc-two';
  one.checked=true;
  const generate=node('create-plan');
  generate.dataset={date:'2026-09-29',planId:'plan',batchKey:'prior',catalogVersion:'catalog'};
  const feedback=node('plan-result'), unapplied=node('unapplied-selection');
  const taskList=node('daily-task-list'), count=node('saved-task-count');
  const scopeSummary=node('quota-summary'), scopeCount=node('document-scope-count');
  const reflection=node('personal-reflection','new personal draft');
  const daily=node('daily-practice'), progress=node('plan-progress'), queue=node('practice-queue');
  let replaced=0, renderedTaskStatus='pending';
  daily.onreplace=replacement=>{replaced++;renderedTaskStatus=replacement.dataset.taskStatus;};
  progress.onreplace=()=>{replaced++;};
  const elements = {'#create-plan':generate,'#plan-result':feedback,'#adopt-legacy':null,
    '#old-percent':oldPercent,'#saved-theory-scope':{textContent:'["doc-one"]'},'#code-target':code,'#theory-target':theory,
    '#unapplied-selection':unapplied,'#daily-task-list':taskList,'#saved-task-count':count,
    '#quota-summary':scopeSummary,'#document-scope-count':scopeCount,
    '#select-all-documents':null};
  const document = {hidden:false, querySelector:selector=>elements[selector] ?? null,
    querySelectorAll:selector=>selector==='.module-scope' ? [one,two] : [],
    getElementById:id=>({'daily-practice':daily,'plan-progress':progress,'practice-queue':queue})[id],
    createElement:id=>node(id), addEventListener(type, handler){this[`on${type}`]=handler;}};
  const copy = () => ({querySelector:selector=>selector==='#create-plan'
    ? {dataset:{batchKey:server.batch.batch_key}}
    : selector==='#saved-theory-scope' ? {textContent:JSON.stringify(server.batch.theory_scope)} : null,
  getElementById:id=>({'daily-practice':Object.assign(node('daily-practice'), {dataset:{taskStatus:server.taskStatus}}),
    'plan-progress':node('plan-progress'), 'practice-queue':node('practice-queue'), 'code-target':node('code-target',String(server.batch.code_target)),
    'old-percent':node('old-percent',String(server.batch.old_percent ?? 40)), 'theory-target':node('theory-target',String(server.batch.theory_target))})[id]});
  const context={document, localStorage:storage, sessionStorage:storage,
    crypto:{randomUUID}, AbortController, setTimeout, clearTimeout,
    DOMParser:class {parseFromString(){return copy();}},
    addEventListener(type,handler){this[`on${type}`]=handler;}};
  context.window=context;
  vm.createContext(context); vm.runInContext(http,context);
  let firstWrite=true, firstRead=true;
  context.requestJSON=async (path, options={})=>{
    if (path==='/api/practice/current') {server.currentReads++;return {batch:server.batch};}
    if (!options.method) throw Error(`Unexpected read ${path}`);
    server.requests.push({path,options});
    const key=options.headers['Idempotency-Key'];
    if (!server.requestResults.has(key)) {
      const body=JSON.parse(options.body);
      server.batch={batch_key:key,plan_id:'plan',code_target:body.code_target,
        theory_target:body.theory_target,theory_scope:body.theory_scope,old_percent:body.old_percent ?? 40};
      server.requestResults.set(key, {...server.batch, shortages:{}});
      server.writes++;
      if (firstWrite && mode==='lost') {firstWrite=false;throw Error('Response lost after save');}
    }
    firstWrite=false;
    return server.requestResults.get(key);
  };
  context.requestText=async ()=>{
    if (firstRead && mode==='get-failed') {firstRead=false;throw Error('Page read failed');}
    firstRead=false;return '<main>saved page</main>';
  };
  vm.runInContext(today,context);
  return {server,context,generate,feedback,unapplied,code,theory,oldPercent,one,two,reflection,
    replaced:()=>replaced, renderedTaskStatus:()=>renderedTaskStatus};
}

function setChoice(page, code, theory, documentId) {
  page.code.value=String(code);page.theory.value=String(theory);
  page.one.checked=documentId==='doc-one';page.two.checked=documentId==='doc-two';
  page.code.oninput();page.one.onchange();
}

async function checkRecovery(mode) {
  const page=mount(mode);
  page.oldPercent.value='25';page.oldPercent.oninput();
  page.generate.onclick(); await settle();
  assert.equal(page.server.writes,1);
  const retry=page.feedback.children.find(item=>item.textContent.includes(
    mode==='lost' ? '恢复上次保存' : '重新读取已保存的题单'));
  assert.ok(retry, `${mode}: recovery entry missing`);
  setChoice(page,7,9,'doc-two');
  page.oldPercent.value='95';page.oldPercent.oninput();
  assert.equal(page.feedback.hidden,false,`${mode}: editing preferences hid the recovery entry`);
  await retry.onclick(); await settle();
  assert.equal(page.oldPercent.value,'95','Newer ratio choice must survive recovery');
  assert.equal(JSON.parse(page.server.requests[0].options.body).old_percent,25,'Frozen request retains the sent ratio');
  assert.equal(page.code.value,'7',`${mode}: new code draft overwritten`);
  assert.equal(page.theory.value,'9',`${mode}: new theory draft overwritten`);
  assert.equal(page.two.checked,true,`${mode}: new document draft overwritten`);
  assert.equal(page.unapplied.hidden,false,`${mode}: new choice not marked unapplied`);
  assert.equal(page.generate.dataset.batchKey,page.server.batch.batch_key);
  assert.equal(page.replaced(),2,`${mode}: saved task regions not refreshed`);
  assert.equal(page.server.writes,1,`${mode}: recovery drew another batch`);
  if (mode==='lost') {
    assert.equal(page.server.requests.length,2);
    assert.equal(page.server.requests[0].options.headers['Idempotency-Key'],
      page.server.requests[1].options.headers['Idempotency-Key']);
    assert.equal(page.server.requests[0].options.body,page.server.requests[1].options.body);
  }
  assert.equal(page.reflection.value,'new personal draft');
  setChoice(page,2,3,'doc-one');
  page.oldPercent.value='25';page.oldPercent.oninput();
  assert.equal(page.unapplied.hidden,true,`${mode}: saved baseline was not updated`);
}

async function main() {
  await checkRecovery('lost');
  await checkRecovery('get-failed');
  const page=mount('normal');
  page.generate.onclick(); await settle();
  assert.equal(page.unapplied.hidden,true, 'Unchanged draft must sync to saved selection');
  assert.equal(page.server.writes,1);

  const stale=mount('lost');
  stale.generate.onclick(); await settle();
  setChoice(stale,7,9,'doc-two');
  const retry=stale.feedback.children.find(item=>item.textContent.includes('恢复上次保存'));
  stale.server.batch={batch_key:'external',plan_id:'plan',code_target:4,
    theory_target:5,theory_scope:['doc-one']};
  await retry.onclick(); await settle();
  assert.match(stale.feedback.textContent,/其他页面更新/);
  assert.equal(stale.replaced(),0,'An old result must not replace the newer task list');
  assert.equal(stale.generate.dataset.batchKey,'prior');
  assert.equal(stale.code.value,'7');
  const readLatest=stale.feedback.children.find(item=>item.textContent==='读取最新题单');
  assert.ok(readLatest, 'Stale result must offer a way to read the latest batch');
  await readLatest.onclick(); await settle();
  assert.equal(stale.generate.dataset.batchKey,'external');
  assert.equal(stale.replaced(),2);
  assert.equal(stale.code.value,'7');
  assert.equal(stale.two.checked,true);
  assert.equal(stale.unapplied.hidden,false);
  assert.equal(stale.server.writes,1,'Read-only recovery must not draw another batch');
  assert.equal(stale.reflection.value,'new personal draft');

  for (const resume of ['pageshow','focus']) {
    const returned=mount('normal');
    setChoice(returned,7,9,'doc-two');
    returned.oldPercent.value='95';returned.oldPercent.oninput();
    returned.server.taskStatus='completed';
    assert.equal(typeof returned.context[`on${resume}`], 'function', `${resume}: no revalidation handler`);
    await returned.context[`on${resume}`]({persisted:false}); await settle();
    assert.equal(returned.renderedTaskStatus(),'completed',`${resume}: completed task still appears pending`);
    assert.equal(returned.server.currentReads,1);
    assert.equal(returned.server.writes,0,'Returning to the list must never redraw a batch');
    assert.equal(returned.code.value,'7');assert.equal(returned.theory.value,'9');
    assert.equal(returned.oldPercent.value,'95');assert.equal(returned.two.checked,true);
    assert.equal(returned.unapplied.hidden,false,'Newer plan choices must survive status refresh');
  }
  console.log('Today recovery behavior checked');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
