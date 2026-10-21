const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {randomUUID} = require('node:crypto');
const http = fs.readFileSync(path.join(__dirname,'../app/static/http.js'),'utf8');
const script = fs.readFileSync(path.join(__dirname,'../app/plugins/sources/static/source_display.js'),'utf8');
const settle = () => new Promise(resolve=>setImmediate(resolve));
const held = () => {let resolve;const promise=new Promise(done=>{resolve=done;});return {promise,resolve};};
function node(){return {dataset:{},value:'',textContent:'',hidden:false,disabled:false,
  addEventListener(type,handler){this[`on${type}`]=handler;}};}
function backend(mode='normal') {
  const server={alias:'',revision:0,writes:0,requests:[],receipts:new Map(),readHooks:[],postHook:null};
  server.state=()=>({source_id:'one',alias:server.alias,revision:server.revision,label:server.alias || '未命名八股文档'});
  server.request=async (url,options={})=>{
    assert.equal(url,'/api/sources/one/display');
    if(!options.method){const value=server.state();return server.readHooks.length?server.readHooks.shift()(value):value;}
    const key=options.headers['Idempotency-Key'],values=JSON.parse(options.body);
    server.requests.push({key,body:options.body});
    if(server.receipts.has(key))return server.receipts.get(key);
    if(values.expected_revision!==server.revision)throw Object.assign(Error('另一页面更新'),{definitelyRejected:true});
    server.alias=values.alias.trim();server.revision++;server.writes++;
    const result=server.state();server.receipts.set(key,result);
    if(mode==='lost' && server.writes===1)throw Error('Response lost');
    if(server.postHook)await server.postHook();
    return result;
  };
  return server;
}
function mount(server,local=new Map(),session=new Map()) {
  const storage=map=>({getItem:key=>map.get(key)??null,setItem:(key,value)=>map.set(key,value),removeItem:key=>map.delete(key)});
  const nodes=Object.fromEntries(['[name="alias"]','[data-source-name-output]','[data-source-name-save]',
    '[data-source-name-retry]','[data-source-name-refresh]','[data-source-name-title]'].map(key=>[key,node()]));
  nodes['[name="alias"]'].value=server.alias;
  const form=Object.assign(node(),{dataset:{sourceDisplay:'one',revision:String(server.revision)},
    querySelector:key=>nodes[key],querySelectorAll:()=>Object.entries(nodes).filter(([key])=>/save|retry|refresh/.test(key)).map(([,value])=>value)});
  const context={document:{querySelector:()=>null,querySelectorAll:()=>[form],addEventListener(){}},localStorage:storage(local),sessionStorage:storage(session),
    crypto:{randomUUID},AbortController,setTimeout,clearTimeout,addEventListener(){}};
  context.window=context;vm.createContext(context);vm.runInContext(http,context);context.requestJSON=server.request;vm.runInContext(script,context);
  return {local,session,context,form,input:nodes['[name="alias"]'],output:nodes['[data-source-name-output]'],
    title:nodes['[data-source-name-title]'],save:nodes['[data-source-name-save]'],retry:nodes['[data-source-name-retry]'],
    edit(value){this.input.value=value;this.input.oninput();},submit(){form.onsubmit({preventDefault(){}});},
    refresh(){return nodes['[data-source-name-refresh]'].onclick();}};
}
async function main(){
  const lost=backend('lost');let page=mount(lost);page.edit('First name');page.submit();await settle();
  assert.equal(page.retry.hidden,false);assert.equal(lost.writes,1);
  page=mount(lost,page.local,page.session);page.edit('Later draft');await page.retry.onclick();await settle();
  assert.equal(page.input.value,'Later draft');assert.equal(page.title.textContent,'First name');
  assert.equal(lost.writes,1);assert.equal(lost.requests[0].key,lost.requests[1].key);assert.equal(lost.requests[0].body,lost.requests[1].body);

  const stale=backend();page=mount(stale);page.edit('Local draft');stale.alias='Other tab';stale.revision=1;
  page.submit();await settle();assert.match(page.output.textContent,/没有保存/);
  assert.equal(page.input.value,'Local draft');assert.equal(page.context.learningStore.get('learning-source-name-one'),null);
  await page.refresh();assert.equal(page.input.value,'Local draft');assert.equal(page.title.textContent,'Other tab');
  page.submit();await settle();assert.equal(stale.alias,'Local draft');

  const failed=backend();page=mount(failed);page.edit('Saved');failed.readHooks.push(()=>{throw Error('Read failed');});
  page.submit();await settle();assert.equal(page.save.disabled,true);assert.match(page.output.textContent,/已保存.*读取.*失败/);
  page.edit('New draft');await page.refresh();assert.equal(page.save.disabled,false);assert.equal(page.input.value,'New draft');

  const delayed=backend(),post=held();delayed.postHook=()=>post.promise;
  page=mount(delayed);page.edit('Saved');page.submit();await settle();page.edit('New');page.edit('Saved');
  delayed.alias='Newer saved name';delayed.revision=2;post.resolve();await settle();await settle();
  assert.equal(page.input.value,'Saved');assert.equal(page.context.tabLearningStore.get('learning-source-name-draft-one'),'Saved');
  assert.equal(page.title.textContent,'Newer saved name');assert.match(page.output.textContent,/此后名称又有更新/);

  const reads=backend(),old=held();page=mount(reads);reads.readHooks.push(value=>old.promise.then(()=>value));
  const first=page.refresh();reads.alias='Latest';reads.revision=1;await page.refresh();old.resolve();await first;
  assert.equal(page.form.dataset.revision,'1');assert.equal(page.title.textContent,'Latest');
  console.log('Source display names: frozen recovery, new drafts, conflicts and stale reads passed');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
