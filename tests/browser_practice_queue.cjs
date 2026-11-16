const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const {randomUUID} = require('node:crypto');
const http = fs.readFileSync('app/static/http.js','utf8');
const source = fs.readFileSync('app/static/practice_queue.js','utf8');
const key = 'learning-practice-queue-action';
function mount(server, persisted = new Map()) {
  const node = () => ({hidden:true,disabled:false,dataset:{},children:[],content:'',
    get textContent(){return this.content;},set textContent(value){this.content=String(value);this.children=[];},
    append(...children){this.children.push(...children);},focus(){this.focused=true;},
    setAttribute(name,value){(this.attributes ||= {})[name]=value;},
    addEventListener(type,handler){this[`on${type}`]=handler;},querySelectorAll(){return this.children;}});
  const output = node(), listeners = [], events = [], locations = [], rows = [];
  const document = {querySelector:selector=>selector==='#practice-queue-operation'?output:null,
    querySelectorAll:()=>rows,
    addEventListener(type,handler){if(type==='click')listeners.push(handler);},createElement:node};
  const storage = {getItem:name=>persisted.get(name)||null,setItem:(name,value)=>persisted.set(name,value),removeItem:name=>persisted.delete(name)};
  const context = {document,localStorage:storage,sessionStorage:storage,crypto:{randomUUID},
    AbortController,setTimeout:(fn, delay)=>setTimeout(fn, delay).unref(),clearTimeout,CustomEvent:class{constructor(type,options){this.type=type;this.bubbles=options?.bubbles;}},
    dispatchEvent:event=>events.push(event.type),location:{assign:path=>locations.push(path)}};
  context.window=context;vm.createContext(context);vm.runInContext(http,context);
  context.requestJSON=async(path,options)=>{
    if(path.endsWith('/cancel')){
      (server.cancellations ||= []).push({path,options});
      if(server.cancelReject)throw Error('<cancel failed>');
      return {status:'cancelled'};
    }
    const requestKey=options.headers['Idempotency-Key'], body=JSON.parse(options.body);
    server.calls.push({path,body,key:requestKey});
    if(server.reject){const error=Error('题目状态已变化');error.definitelyRejected=true;throw error;}
    if(!server.receipts.has(requestKey)) {
      server.writes++;
      server.receipts.set(requestKey,{task_ids:body.tasks?body.tasks.map(task=>task.id):[body.id],status:body.tasks?'cancelled':'pending'});
    }
    if(server.lose){server.lose=false;throw Error('Response lost after commit');}
    return server.receipts.get(requestKey);
  };
  vm.runInContext(source,context);
  return {context,output,rows,persisted,events,locations,
    async cancel(control){for(const listener of listeners)await listener({target:{closest:selector=>selector==='[data-cancel-task]'?control:null}});},
    async click(control){for(const listener of listeners)await listener({target:{closest:selector=>selector.includes('data-abandon')?control:null}});},
    action(label){const button=this.output.children.find(child=>child.textContent===label);assert.ok(button,label);return button.onclick();}};
}
function row(id,status='pending') {return {dataset:{taskId:id,taskStatus:status,cancelledAt:''},
  removed:false, remove(){this.removed=true;}};}
function abandon(task){return {dataset:{abandonTask:task.dataset.taskId},closest:()=>task};}
function server(){return {calls:[],receipts:new Map(),writes:0,lose:false,reject:false};}
async function verifyFreeRefreshAfterAbandonment() {
  const freeSource = fs.readFileSync('app/plugins/free_practice/static/free_practice.js', 'utf8');
  const mountFree = () => {
    const node = () => ({
      value: '', dataset: {}, children: [],
      append(...children) { this.children.push(...children); },
      replaceChildren(...children) { this.children = children; },
      querySelectorAll() { return this.children; },
      addEventListener(type, handler) { this[type] = handler; },
      reportValidity() { return true; },
    });
    const fields = new Map();
    const panel = {
      ...node(), dataset: {kind: 'code', originalLimit: '20', variantLimit: '4'},
      querySelector(selector) {
        if (!fields.has(selector)) fields.set(selector, node());
        return fields.get(selector);
      },
    };
    panel.querySelector('.free-source').value = 'original';
    panel.querySelector('.free-mode').value = 'random';
    panel.querySelector('.free-count').value = '2';
    const tasks = ['a', 'b'].map(id => ({id, status: 'pending', prompt: id, question_type: 'code'}));
    const state = tasks => {
      const batch = {status: 'complete', result: {added: 2, tasks}};
      return {code: {batch, result_batch: batch, earlier: []}};
    };
    const requests = [], submissions = [], listeners = new Map(), timers = new Map();
    const request = path => {
      if (path.endsWith('/restore')) return new Promise(() => {});
      assert.equal(path, '/api/free-practice/state');
      return new Promise(resolve => requests.push(resolve));
    };
    const ctx = {
      document: {
        hidden: false,
        addEventListener() {},
        querySelector: () => ({textContent: JSON.stringify(state(tasks))}),
        querySelectorAll: () => [panel],
        createElement: node,
      },
      learningStore: {get: () => null},
      requestJSON: request,
      savedRequest: () => new Promise(resolve => submissions.push(resolve)),
      setTimeout(fn) { const id = Symbol(); timers.set(id, fn); return id; },
      clearTimeout(id) { timers.delete(id); },
      addEventListener(type, handler) { listeners.set(type, handler); },
    };
    ctx.window = ctx;
    vm.runInNewContext(freeSource, ctx);
    return {
      oldState: state(tasks),
      currentState: state([{...tasks[0], status: 'cancelled'}, tasks[1]]),
      ids: () => panel.querySelector('.free-result').children.map(card => card.dataset.taskId).join(','),
      removeFirst: () => panel.querySelector('.free-result').children.shift(),
      refresh: () => listeners.get('focus')(),
      queueChanged: () => listeners.get('learning-practice-queue-changed')(),
      submit: () => panel.querySelector('form').submit({preventDefault() {}}),
      runTimers: () => {
        const pending = [...timers.values()];
        timers.clear();
        return Promise.all(pending.map(fn => fn()));
      },
      requests, submissions,
    };
  };
  const page = mountFree();
  assert.equal(page.ids(), 'a,b');
  const stale = page.refresh();
  assert.equal(page.requests.length, 1);
  page.removeFirst();
  page.queueChanged();
  page.requests[0](page.oldState);
  await stale;
  assert.equal(page.ids(), 'b', 'A read started before abandonment must not render the removed row');
  const refreshed = page.runTimers();
  assert.equal(page.requests.length, 2, 'A change received during refresh must schedule a fresh read');
  page.requests[1](page.currentState);
  await refreshed;
  assert.equal(page.ids(), 'b');

  const submitting = mountFree();
  submitting.submit();
  assert.equal(submitting.submissions.length, 1);
  submitting.removeFirst();
  submitting.queueChanged();
  submitting.submissions[0](submitting.oldState.code.batch);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(submitting.ids(), 'b', 'An earlier batch reply must not restore an abandoned row');
  const refreshedAfterSubmit = submitting.runTimers();
  assert.equal(submitting.requests.length, 1);
  submitting.requests[0](submitting.currentState);
  await refreshedAfterSubmit;
  assert.equal(submitting.ids(), 'b');
}

async function main(){
  const cancellation=server(), cancelPage=mount(cancellation), notifications=[], errors=[];
  const pending={removed:false,parentElement:{dispatchEvent:event=>notifications.push(event)},remove(){this.removed=true;}};
  const control={dataset:{cancelTask:'cancelled-task'},disabled:false,
    closest:selector=>selector==='.task-row'?pending:null,after:node=>errors.push(node)};
  cancelPage.context.learningStore.set('learning-draft-cancelled-task','preserved draft');
  await cancelPage.cancel(control);
  assert.equal(cancellation.cancellations.length,1);
  assert.equal(cancellation.cancellations[0].path,'/api/tasks/cancelled-task/cancel');
  assert.equal(cancellation.cancellations[0].options.method,'POST');
  assert.equal(cancellation.cancellations[0].options.headers['X-Requested-With'],'learning-practice');
  assert.equal(pending.removed,true);assert.equal(control.disabled,true);
  assert.equal(notifications[0].type,'learning-task-cancelled');assert.equal(notifications[0].bubbles,true);
  assert.equal(cancelPage.context.learningStore.get('learning-draft-cancelled-task'),'preserved draft');
  cancellation.cancelReject=true;pending.removed=false;control.disabled=false;
  await cancelPage.cancel(control);
  assert.equal(pending.removed,false);assert.equal(control.disabled,false);
  assert.equal(notifications.length,1);assert.equal(errors[0].attributes.role,'status');
  assert.equal(errors[0].textContent,'<cancel failed>');
  await cancelPage.cancel(null);assert.equal(cancellation.cancellations.length,2);
  const data=server(), page=mount(data), task=row('untouched');
  page.context.learningStore.set('learning-draft-untouched','original answer draft');
  page.rows.push(task);
  data.lose=true;
  await page.click(abandon(task));
  assert.equal(data.calls.length,1,'One click submits without a confirmation');
  assert.equal(data.writes,1);assert.match(page.output.textContent,/结果尚未确认/);
  assert.equal(task.removed,false,'An unconfirmed network outcome must not hide the row');
  const frozen=page.context.learningStore.get(key);
  task.dataset.taskStatus='in_progress';
  page.context.learningStore.set('learning-draft-untouched','newer answer draft');
  const reopened=mount(data,page.persisted);reopened.rows.push(task);
  await reopened.action('恢复上次放弃');
  assert.equal(task.removed,true);
  assert.equal(data.writes,1,'Recovering a lost response must reuse the original receipt');
  assert.equal(data.calls[1].key,frozen.key);assert.equal(data.calls[1].body.tasks[0].status,'pending');
  assert.equal(reopened.context.learningStore.get(key),null);
  assert.equal(reopened.context.learningStore.get('learning-draft-untouched'),'newer answer draft');
  assert.ok(reopened.events.includes('learning-practice-queue-changed'));

  const grouped=server(), batch=mount(grouped), tasks=[row('pending'),row('started','in_progress'),row('done','completed')];
  batch.rows.push(...tasks);
  await batch.click({dataset:{abandonBatch:''},closest:()=>({querySelectorAll:()=>tasks})});
  assert.equal(grouped.calls[0].body.tasks.length,2);
  assert.match(batch.output.textContent,/已放弃 2 题/);
  assert.deepEqual(tasks.map(item=>item.removed),[true,true,false]);
  assert.equal(grouped.calls[0].body.tasks[1].status,'in_progress');

  const rejected=server();rejected.reject=true;const conflict=mount(rejected);
  const conflictRow=row('conflict');
  conflict.rows.push(conflictRow);await conflict.click(abandon(conflictRow));
  assert.equal(conflictRow.removed,false);
  assert.equal(conflict.context.learningStore.get(key),null);assert.match(conflict.output.textContent,/状态已变化/);

  const restoration=server(), archive=mount(restoration), archived=row('archived','cancelled');
  archived.dataset.cancelledAt='2026-10-29T12:00:00+00:00';
  restoration.lose=true;
  await assert.rejects(archive.context.savedRequest(key,'/api/practice/recover',{
    id:archived.dataset.taskId,cancelled_at:archived.dataset.cancelledAt,
  }), error=>Boolean(error.pending));
  const retry=mount(restoration,archive.persisted);await retry.action('恢复上次找回请求');
  assert.equal(restoration.writes,1);assert.equal(restoration.calls[1].path,'/api/practice/recover');
  assert.equal(restoration.calls[1].body.cancelled_at,archived.dataset.cancelledAt);
  assert.equal(retry.locations[0],'/practice/archived');
  await verifyFreeRefreshAfterAbandonment();
  console.log('Immediate abandonment, atomic selection, frozen recovery, and free-practice reload checked');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
