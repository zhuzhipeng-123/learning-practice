const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {randomUUID} = require('node:crypto');
const http = fs.readFileSync(path.join(__dirname, '../app/static/http.js'), 'utf8');
const script = fs.readFileSync(path.join(__dirname, '../app/static/module_settings.js'), 'utf8');
const settle = () => new Promise(resolve => setImmediate(resolve));
const deferred = () => { let resolve; const promise = new Promise(done => {resolve=done;}); return {promise,resolve}; };
const clone = value => JSON.parse(JSON.stringify(value));
function node() {
  return {hidden:false, disabled:false, checked:false, dataset:{}, textContent:'',
    addEventListener(type, handler){this[`on${type}`]=handler;}};
}
function mount(server, local=new Map(), session=new Map()) {
  const storage = map => ({getItem:key=>map.get(key) ?? null,
    setItem:(key,value)=>map.set(key,value), removeItem:key=>map.delete(key)});
  const selectors = ['[name="desired_enabled"]','[data-module-retry]','[data-module-save]',
    '[data-module-impact]','[data-module-state]','[data-module-current]',
    '[data-module-jobs]','[data-module-data]','[data-module-output]'];
  const elements = Object.fromEntries(selectors.map(key=>[key,node()]));
  const form = Object.assign(node(), {dataset:{pluginModule:'sources'},
    querySelector:key=>elements[key], querySelectorAll:()=>[elements['[data-module-retry]'], elements['[data-module-save]']]});
  const roots = Object.fromEntries(['#module-settings-output','#module-settings-refresh',
    '#module-restart-notice','#module-state'].map(key=>[key,node()]));
  roots['#module-state'].textContent=JSON.stringify(server.state());
  const root={querySelector:key=>roots[key], querySelectorAll:()=>[form]};
  const context={document:{querySelector:()=>root,addEventListener(){}},
    localStorage:storage(local),sessionStorage:storage(session),crypto:{randomUUID},
    AbortController,setTimeout,clearTimeout,addEventListener(type,handler){this[`on${type}`]=handler;}};
  context.window=context; vm.createContext(context); vm.runInContext(http,context);
  context.requestJSON=server.request; vm.runInContext(script,context);
  return {context,local,session,form,roots, elements,
    choice:elements['[name="desired_enabled"]'],output:elements['[data-module-output]'],
    retry:elements['[data-module-retry]'],save:elements['[data-module-save]'],
    edit(value){this.choice.checked=value;this.choice.onchange();},
    submit(){form.onsubmit({preventDefault(){}});},
    refresh(){return roots['#module-settings-refresh'].onclick();}};
}
function backend(mode='normal') {
  const server={desired:true,revision:1,writes:0,requests:[],receipts:new Map(),readHooks:[],postHook:null,first:true};
  server.state=()=>({restart_required:!server.desired,modules:[{id:'sources',revision:server.revision,
    desired_enabled:server.desired,effective_enabled:true,next_enabled:server.desired,
    code_present:true,status:server.desired?'enabled':'pending_disable',status_label:'状态',
    impact:{on:[],off:[]},optional_dependents:[],required_modules:[],
    jobs:{queued:0,running:0,paused:0},saved_tables:13,saved_assets:0}]});
  server.request=async (url, options={})=>{
    if (!options.method) {
      assert.equal(url,'/api/modules');
      const value=server.state();
      return server.readHooks.length ? server.readHooks.shift()(value) : value;
    }
    assert.equal(url,'/api/modules/sources');
    const key=options.headers['Idempotency-Key'], values=JSON.parse(options.body);
    server.requests.push({key,body:options.body});
    if (server.receipts.has(key)) return clone(server.receipts.get(key));
    if (values.expected_revision!==server.revision) throw Object.assign(Error('另一页面更新'),{definitelyRejected:true});
    if (values.desired_enabled!==server.desired) server.revision++;
    server.desired=values.desired_enabled;server.writes++;
    const result={id:'sources',desired_enabled:server.desired,revision:server.revision};
    server.receipts.set(key,result);
    if (server.first && mode==='lost') {server.first=false;throw Error('response lost');}
    server.first=false;
    if(server.postHook) await server.postHook();
    return clone(result);
  };
  return server;
}
async function main() {
  const lost=backend('lost'); let page=mount(lost);
  page.edit(false);page.submit();await settle();
  assert.equal(lost.writes,1);assert.equal(page.retry.hidden,false);
  page=mount(lost,page.local,page.session);page.edit(true);
  await page.retry.onclick();await settle();
  assert.equal(page.choice.checked,true);assert.equal(lost.desired,false);
  assert.equal(lost.writes,1);assert.equal(lost.requests[0].key,lost.requests[1].key);
  assert.equal(lost.requests[0].body,lost.requests[1].body);
  assert.equal(page.retry.hidden,true);assert.equal(page.save.disabled,false);

  const stale=backend();page=mount(stale);page.edit(false);stale.revision=2;
  page.submit();await settle();
  assert.equal(page.context.learningStore.get('learning-module-sources'),null);
  assert.equal(page.choice.checked,false);assert.match(page.output.textContent,/没有保存/);
  await page.refresh();page.submit();await settle();assert.equal(stale.desired,false);

  const unread=backend();page=mount(unread);page.edit(false);
  unread.readHooks.push(()=>{throw Error('read failed');});page.submit();await settle();
  assert.equal(page.save.disabled,true);assert.match(page.output.textContent,/已保存.*读取失败/);
  page.edit(true);await page.refresh();assert.equal(page.choice.checked,true);
  assert.equal(page.save.disabled,false);assert.equal(page.form.dataset.revision,'2');

  const later=backend(), held=deferred();later.postHook=()=>held.promise;
  page=mount(later);page.edit(false);page.submit();await settle();
  page.edit(true);page.edit(false);later.desired=true;later.revision=3;
  held.resolve();await settle();await settle();
  assert.equal(page.choice.checked,false,'Late response cleared a newer same-valued draft');
  assert.equal(page.form.dataset.revision,'3');assert.match(page.output.textContent,/此后配置已有更新/);
  assert.equal(page.context.tabLearningStore.get('learning-module-draft-sources'),false);

  const reads=backend(), first=deferred();page=mount(reads);
  reads.readHooks.push(value=>first.promise.then(()=>value));const oldRead=page.refresh();
  reads.desired=false;reads.revision=2;await page.refresh();first.resolve();await oldRead;
  assert.equal(page.form.dataset.revision,'2','A stale GET replaced newer module state');
  assert.equal(page.choice.checked,false);
  console.log('Plugin settings recovery behavior checked');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
