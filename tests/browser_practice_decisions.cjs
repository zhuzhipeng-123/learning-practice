const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const {randomUUID} = require('node:crypto');
const httpSource = fs.readFileSync(path.join(__dirname, '../app/static/http.js'), 'utf8');
const practiceSource = fs.readFileSync(path.join(__dirname, '../app/static/practice.js'), 'utf8');
const settle = () => new Promise(resolve => setImmediate(resolve));

function mount(kind, {status='in_progress', saved=new Map(), request=async () => ({})}={}) {
  const panels=[];
  const node = () => ({dataset:{}, disabled:false, hidden:false, value:'', children:[],
    get textContent() { return this.text || ''; },
    set textContent(value) { this.text=value; this.children=[]; },
    addEventListener(type, handler) { this[`on${type}`]=handler; },
    append(...items) { this.children.push(...items); },
    setAttribute(name, value) { this[name]=value; }, after(){}, before(child){panels.push(child);}});
  const card=node(), result=node(), question=node(), hint=node();
  const answer=node(), note=node(), level=node(), normal=node(), unable=node();
  card.dataset={taskId:'decision', questionId:'q', questionVersion:'v', questionType:kind, taskStatus:status};
  normal.dataset.codeResult='can_solve'; unable.dataset.codeResult='cannot_solve';
  const editing=status==='in_progress';
  const elements={'[data-task-id]':card, '#result':result, '#question-content':question,
    '#mastery-submit-hint':hint, ...(editing ? {'#note':note,
      ...(kind==='theory' ? {'#answer':answer} : {}),
      '#answer,#note':answer, '#mastery-level':level,
      '#submit-theory':kind==='theory' ? normal : null,
      '#submit-unable':kind==='theory' ? unable : null} : {})};
  const document={querySelector:s => elements[s] || null,
    querySelectorAll:s => !editing ? [] : s==='[data-code-result]' ? (kind==='code' ? [normal,unable] : [])
      : s==='[data-code-result],#submit-theory' ? (kind==='code' ? [normal,unable] : [normal]) : [],
    createElement:node, addEventListener(){}};
  const storage={getItem:k=>saved.get(k) ?? null, setItem:(k,v)=>saved.set(k,v), removeItem:k=>saved.delete(k)};
  let reloads=0;
  const context={document,localStorage:storage,sessionStorage:{getItem:()=>null,removeItem(){},setItem(){}},
    crypto:{randomUUID}, AbortController, setTimeout, clearTimeout,
    location:{reload(){reloads++;}}, learningMaterials:{render(){},showLoadFailure(){}}, renderModelText(){}};
  context.window=context; vm.createContext(context); vm.runInContext(httpSource,context);
  context.requestJSON=request; vm.runInContext(practiceSource,context);
  return {context,result,answer,note,level,normal,unable,hint,panels,reloads:()=>reloads};
}

async function preventContradiction(kind) {
  const writes=[];
  const ui=mount(kind,{request:async (url,options={})=>{if(options.method==='POST') writes.push({url,options});return {};}});
  await settle();
  ui.level.value='proficient'; ui.level.onchange();
  assert.equal(ui.unable.disabled,true);
  assert.equal(ui.normal.disabled,false);
  assert.equal(ui.hint.hidden,false);
  ui.unable.onclick(); await settle();
  assert.equal(writes.length,0,'An inconsistent action cannot start or submit an attempt');
  assert.equal(ui.level.value,'proficient','The UI must not silently downgrade the user’s selection');
  ui.level.value='partial'; ui.level.onchange();
  assert.equal(ui.unable.disabled,false);
  if(kind==='theory') { ui.answer.value='An answer to retain'; ui.answer.oninput(); }
  ui.note.value='My reason'; ui.note.oninput();
  ui.unable.onclick(); await settle();
  const saved=writes.find(x=>x.url.endsWith(kind==='code' ? '/code-submit' : '/unable-submit'));
  assert.equal(JSON.parse(saved.options.body).mastery_level,'partial');
  assert.equal(JSON.parse(saved.options.body).note,'My reason');
  if(kind==='code') assert.ok(!('answer_text' in JSON.parse(saved.options.body)),'New code requests collect notes only');
  assert.equal(ui.reloads(),1);
  if(kind==='theory') assert.equal(ui.context.learningStore.get('learning-draft-decision'),'An answer to retain');
}

async function recoverFrozenSubmission(kind,status) {
  const values={mastery_level:'vague',note:'Frozen note',entry_mode:'web',submitted_at:'2026-09-11T08:00:00Z',
    ...(kind==='code' ? {code_self_result:'cannot_solve',answer_text:'Frozen code'} : {})};
  const pending={path:`/api/tasks/decision/${kind==='code' ? 'code' : 'unable'}-submit`,method:'POST',key:'frozen-original',values};
  const saved=new Map([
    ['learning-submit-decision',JSON.stringify(pending)],
    ['learning-draft-decision',JSON.stringify(kind==='code' ? 'Newer note' : 'Newer answer')],
    [kind==='code' ? 'learning-code-answer-draft-decision' : 'learning-note-draft-decision',JSON.stringify(kind==='code' ? 'Newer code' : 'Newer note')],
  ]);
  const writes=[];
  const ui=mount(kind,{status,saved,request:async (url,options={})=>{
    if(options.method!=='POST') return {};
    writes.push({url,options});
    if(writes.length===1) throw new Error('A second uncertain response');
    return {task_completed:true};
  }});
  await settle();
  if(status==='in_progress') { ui.level.value='proficient'; ui.level.onchange(); assert.equal(ui.unable.disabled,true); }
  assert.equal(writes.length,0,'Restoring the page cannot submit anything');
  let retry=ui.result.children.find(x=>x.textContent==='重试上次提交');
  assert.ok(retry,'Frozen recovery must be visible without opening any optional control');
  await retry.onclick();
  retry=ui.result.children.find(x=>x.textContent==='重试上次提交');
  assert.ok(retry,'Another uncertain response must leave recovery reachable');
  await retry.onclick();
  assert.equal(writes.length,2);
  for(const write of writes) {
    assert.equal(write.url,pending.path);
    assert.equal(write.options.method,pending.method);
    assert.equal(write.options.headers['Idempotency-Key'],pending.key);
    assert.equal(write.options.body,JSON.stringify(values));
  }
  assert.equal(ui.context.learningStore.get('learning-submit-decision'),null);
  assert.equal(ui.context.learningStore.get('learning-draft-decision'),kind==='code' ? 'Newer note' : 'Newer answer');
  assert.equal(ui.context.learningStore.get(kind==='code' ? 'learning-code-answer-draft-decision' : 'learning-note-draft-decision'),kind==='code' ? 'Newer code' : 'Newer note');
  assert.equal(ui.reloads(),1);
}

(async () => {
  const oldDrafts=new Map([['learning-code-answer-draft-decision',JSON.stringify('Legacy code draft')]]);
  const legacy=mount('code',{saved:oldDrafts});
  assert.equal(legacy.panels.length,1,'Pending code tasks retain a visible copyable legacy draft');
  assert.equal(legacy.panels[0].children[0].children[0].value,'Legacy code draft');
  assert.equal(legacy.panels[0].children[0].children[0].readOnly,true);
  legacy.context.learningStore.set('learning-code-answer-draft-decision','Newer legacy draft');
  legacy.panels[0].children[1].onclick();
  assert.equal(legacy.context.learningStore.get('learning-code-answer-draft-decision'),'Newer legacy draft');
  for(const kind of ['code','theory']) {
    await preventContradiction(kind);
    for(const status of ['in_progress','completed','cancelled']) await recoverFrozenSubmission(kind,status);
  }
  console.log('Practice choices prevent contradictions; frozen retries remain visible and preserve newer drafts');
})().catch(error=>{console.error(error);process.exitCode=1;});
