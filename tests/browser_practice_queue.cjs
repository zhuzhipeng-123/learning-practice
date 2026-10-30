const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const {randomUUID} = require('node:crypto');
const http = fs.readFileSync('app/static/http.js','utf8');
const source = fs.readFileSync('app/static/practice_queue.js','utf8');
const key = 'learning-practice-queue-action';
function mount(server, persisted = new Map()) {
  const node = () => ({hidden:true,disabled:false,dataset:{},children:[],content:'',
    get textContent(){return this.content;},set textContent(value){this.content=String(value);this.children=[];},
    append(...children){this.children.push(...children);},scrollIntoView(){},
    addEventListener(type,handler){this[`on${type}`]=handler;},querySelectorAll(){return this.children;}});
  const output = node(), listeners = [], events = [], locations = [];
  const document = {querySelector:selector=>selector==='#practice-queue-operation'?output:null,
    addEventListener(type,handler){if(type==='click')listeners.push(handler);},createElement:node};
  const storage = {getItem:name=>persisted.get(name)||null,setItem:(name,value)=>persisted.set(name,value),removeItem:name=>persisted.delete(name)};
  const context = {document,localStorage:storage,sessionStorage:storage,crypto:{randomUUID},
    AbortController,setTimeout,clearTimeout,CustomEvent:class{constructor(type){this.type=type;}},
    dispatchEvent:event=>events.push(event.type),location:{assign:path=>locations.push(path)}};
  context.window=context;vm.createContext(context);vm.runInContext(http,context);
  context.requestJSON=async(path,options)=>{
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
  return {context,output,persisted,events,locations,
    click(control){for(const listener of listeners)listener({target:{closest:selector=>selector.includes('data-abandon')?control:null}});},
    action(label){const button=output.children.find(child=>child.textContent===label);assert.ok(button,label);return button.onclick();}};
}
function row(id,status='pending') {return {dataset:{taskId:id,taskStatus:status,cancelledAt:''}};}
function abandon(task){return {dataset:{abandonTask:task.dataset.taskId},closest:()=>task};}
function server(){return {calls:[],receipts:new Map(),writes:0,lose:false,reject:false};}
async function main(){
  const data=server(), page=mount(data), task=row('untouched');
  page.context.learningStore.set('learning-draft-untouched','original answer draft');
  page.click(abandon(task));assert.equal(data.calls.length,0,'Selecting abandonment must not write before confirmation');
  data.lose=true;await page.action('确认放弃');
  assert.equal(data.writes,1);assert.match(page.output.textContent,/结果尚未确认/);
  const frozen=page.context.learningStore.get(key);
  task.dataset.taskStatus='in_progress';
  page.context.learningStore.set('learning-draft-untouched','newer answer draft');
  const reopened=mount(data,page.persisted);await reopened.action('恢复上次放弃');
  assert.equal(data.writes,1,'Recovering a lost response must reuse the original receipt');
  assert.equal(data.calls[1].key,frozen.key);assert.equal(data.calls[1].body.tasks[0].status,'pending');
  assert.equal(reopened.context.learningStore.get(key),null);
  assert.equal(reopened.context.learningStore.get('learning-draft-untouched'),'newer answer draft');
  assert.ok(reopened.events.includes('learning-practice-queue-changed'));

  const grouped=server(), batch=mount(grouped), tasks=[row('pending'),row('started','in_progress'),row('done','completed')];
  batch.click({dataset:{abandonBatch:''},closest:()=>({querySelectorAll:()=>tasks})});
  await batch.action('确认放弃');assert.equal(grouped.calls[0].body.tasks.length,2);
  assert.equal(grouped.calls[0].body.tasks[1].status,'in_progress');

  const rejected=server();rejected.reject=true;const conflict=mount(rejected);
  conflict.click(abandon(row('conflict')));await conflict.action('确认放弃');
  assert.equal(conflict.context.learningStore.get(key),null);assert.match(conflict.output.textContent,/状态已变化/);

  const restoration=server(), archive=mount(restoration), archived=row('archived','cancelled');
  archived.dataset.cancelledAt='2026-10-29T12:00:00+00:00';
  archive.click({dataset:{recoverTask:'archived'},closest:()=>archived});
  restoration.lose=true;await archive.action('确认找回并继续');
  const retry=mount(restoration,archive.persisted);await retry.action('恢复上次找回请求');
  assert.equal(restoration.writes,1);assert.equal(restoration.calls[1].path,'/api/practice/recover');
  assert.equal(restoration.calls[1].body.cancelled_at,archived.dataset.cancelledAt);
  assert.equal(retry.locations[0],'/practice/archived');
  console.log('Practice queue confirmation, atomic selection, frozen recovery and draft preservation checked');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
