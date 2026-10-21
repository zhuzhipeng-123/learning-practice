const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {randomUUID}=require('node:crypto');
const http=fs.readFileSync(path.join(__dirname,'../app/static/http.js'),'utf8');
const script=fs.readFileSync(path.join(__dirname,'../app/plugins/wiki/static/wiki.js'),'utf8');
const settle=()=>new Promise(resolve=>setImmediate(resolve));
const held=()=>{let resolve;const promise=new Promise(done=>resolve=done);return {promise,resolve};};
function node(){return {dataset:{},textContent:'',value:'',hidden:false,disabled:false,children:[],
  addEventListener(type,handler){this['on'+type]=handler;},replaceChildren(...items){this.children=items;this.textContent='';},append(...items){this.children.push(...items);}};}
function backend(){
 const server={version:1,revision:'r1',body:'PRIVATE ORIGINAL NOTE',writes:0,exposures:0,reads:0,requests:[],receipts:new Map(),lost:null,hook:null,readHooks:[]};
 server.metadata=()=>({id:'topic',version:server.version,current_revision_id:server.revision});
 server.request=async(path,options={})=>{
  if(server.unavailable)throw Object.assign(Error('Wiki module unavailable'),{status:404,definitelyRejected:false,moduleId:'wiki'});
  if(!options.method){server.reads++;const value=server.metadata();return server.readHooks.length?server.readHooks.shift()(value):value;}
  const key=options.headers['Idempotency-Key'],values=JSON.parse(options.body),kind=path.split('/').at(-1);server.requests.push({path,key,body:options.body});
  if(server.receipts.has(key))return server.receipts.get(key);
  if(kind==='topics' || kind==='metadata' || kind==='relations'){
   if(kind==='metadata' && values.expected_version!==server.version)throw Object.assign(Error('metadata conflict'),{status:409,definitelyRejected:true});
   if(kind==='relations' && values.expected_from_version!==server.version)throw Object.assign(Error('relation conflict'),{status:409,definitelyRejected:true});
   server.writes++;if(kind!=='topics')server.version++;
   const result={...server.metadata(),id:kind==='topics'?'new-topic':'topic',title:values.title};server.receipts.set(key,result);
   if(server.lost===kind){server.lost=null;throw Error('Response lost');}return result;
  }
  if(values.expected_topic_version!==server.version || values.expected_revision_id!==server.revision)throw Object.assign(Error('主题已更新'),{status:409,definitelyRejected:true});
  let result;
  if(kind==='reveal'){server.exposures++;result={topic_id:'topic',topic_version:server.version,revision_id:server.revision,body_text:server.body,citations:[],exposed_at:'first-time'};}
  else {server.writes++;server.version++;server.revision='r'+server.version;server.body=values.body_text;result=server.metadata();}
  server.receipts.set(key,result);
  if(server.lost===kind){server.lost=null;throw Error('Response lost');}
  if(server.hook)await server.hook(kind);
  return result;
 };return server;
}
function mount(server,local=new Map(),session=new Map(),withRelation=false){
 const storage=map=>({getItem:key=>map.get(key)??null,setItem:(key,value)=>map.set(key,value),removeItem:key=>map.delete(key)});
 const keys=['#wiki-app','#wiki-status','#wiki-retry','#wiki-body','#wiki-editor','#wiki-note-output','#wiki-citations',
  '#wiki-save','#wiki-citation-read','#wiki-reveal','#wiki-edit','#wiki-note-refresh','#wiki-add-url','#wiki-add-source',
  '#wiki-create','#wiki-metadata','#wiki-classify','#wiki-preview-previous','#wiki-preview-next','#wiki-adopt','#wiki-question-search','#wiki-search-previous','#wiki-search-next'];
 const nodes=Object.fromEntries(keys.map(key=>[key,node()]));nodes['#wiki-app'].dataset={topic:'topic',version:String(server.version),revision:server.revision};
 for(const key of ['#wiki-create','#wiki-metadata'])nodes[key].elements={title:node(),parent_id:node(),sort_order:node(),archived:node()};
 if(withRelation){nodes['#wiki-relation-status']=node();nodes['#wiki-relation-retry']=node();nodes['#wiki-relation-form']=node();nodes['#wiki-relation-form'].elements={target:Object.assign(node(),{value:'peer',selectedIndex:0,options:[{dataset:{version:'1'}},{dataset:{version:'1'}}]}),kind:Object.assign(node(),{value:'related'})};}
 nodes['#wiki-editor'].hidden=true;nodes['#wiki-note-output'].hidden=true;
 const document={querySelector:key=>nodes[key]||null,querySelectorAll:()=>[],createElement:()=>node(),addEventListener(){}};
 const context={document,crypto:{randomUUID},localStorage:storage(local),sessionStorage:storage(session),AbortController,setTimeout,clearTimeout,location:{assign(url){context.destination=url;}}};context.window=context;
 vm.createContext(context);vm.runInContext(http,context);context.requestJSON=server.request;context.renderModelText=(target,value)=>target.textContent=value;vm.runInContext(script,context);
 return {nodes,local,session,context,input:nodes['#wiki-body'],status:nodes['#wiki-status'],retry:nodes['#wiki-retry'],
   edit(value){this.input.value=value;this.input.oninput();},reveal(){return nodes['#wiki-reveal'].onclick();},
   open(){return nodes['#wiki-edit'].onclick();},refresh(){return nodes['#wiki-note-refresh'].onclick();},
   save(){return nodes['#wiki-editor'].onsubmit({preventDefault(){}});}};
}
async function main(){
 const first=backend();let page=mount(first);assert.equal(first.requests.length,0);assert.equal(first.reads,0);assert.equal(page.input.value,'');
 await page.open();assert.equal(first.exposures,1);assert.equal(page.input.value,first.body);assert.equal(page.nodes['#wiki-editor'].hidden,false);
 page.edit('Saved draft');await page.save();assert.equal(first.body,'Saved draft');assert.equal(first.writes,1);

 const lost=backend();lost.lost='revision';page=mount(lost);await page.open();page.edit('First saved');await page.save();assert.equal(page.retry.hidden,false);
 page=mount(lost,page.local,page.session);page.edit('Later draft');await page.retry.onclick();assert.equal(lost.writes,1);assert.equal(page.input.value,'Later draft');assert.equal(page.retry.hidden,true);
 const posts=lost.requests.filter(value=>value.path.endsWith('revision'));assert.equal(posts[0].key,posts[1].key);assert.equal(posts[0].body,posts[1].body);

 const revealLost=backend();revealLost.lost='reveal';page=mount(revealLost);await page.open();assert.equal(page.retry.hidden,false);
 page=mount(revealLost,page.local,page.session);assert.equal(revealLost.exposures,1);await page.retry.onclick();assert.equal(revealLost.exposures,1);assert.equal(page.nodes['#wiki-note-output'].textContent,'PRIVATE ORIGINAL NOTE');

 const two=backend(),shared=new Map();const a=mount(two,shared),b=mount(two,shared);await a.open();await b.open();a.edit('Tab A');await a.save();b.edit('Tab B');await b.save();
 assert.equal(two.body,'Tab A');assert.equal(b.input.value,'Tab B');assert.match(b.status.textContent,/没有保存/);assert.equal(b.nodes['#wiki-save'].disabled,true);
 await b.refresh();assert.equal(b.input.value,'Tab B');assert.equal(b.nodes['#wiki-note-output'].textContent,'Tab A');await b.save();assert.equal(two.body,'Tab B');

 const delayed=backend(),hold=held();page=mount(delayed);await page.open();delayed.hook=kind=>kind==='revision'?hold.promise:undefined;
 page.edit('Saved');const oldSave=page.save();await settle();page.edit('Newer draft');delayed.body='External newer note';delayed.version++;delayed.revision='r'+delayed.version;hold.resolve();await oldSave;
 assert.equal(page.input.value,'Newer draft');assert.equal(page.nodes['#wiki-save'].disabled,true);assert.match(page.status.textContent,/又有更新/);

 const readFailure=backend();page=mount(readFailure);await page.open();readFailure.readHooks.push(()=>{throw Error('Read failed');});page.edit('Saved');await page.save();assert.equal(readFailure.writes,1);assert.equal(page.nodes['#wiki-save'].disabled,true);assert.match(page.status.textContent,/已保存.*读取.*失败/);
 page.edit('Still here');await page.refresh();assert.equal(page.input.value,'Still here');

 const createServer=backend();createServer.lost='topics';page=mount(createServer);let form=page.nodes['#wiki-create'];
 form.elements.title.value='First topic';await form.onsubmit({preventDefault(){},currentTarget:form});
 form.elements.title.value='Later topic';if(form.oninput)form.oninput();
 page=mount(createServer,page.local,page.session);assert.equal(page.nodes['#wiki-create'].elements.title.value,'Later topic');
 await page.retry.onclick();assert.equal(createServer.writes,1);assert.equal(page.nodes['#wiki-create'].elements.title.value,'Later topic');

 const metaServer=backend();metaServer.lost='metadata';page=mount(metaServer);form=page.nodes['#wiki-metadata'];
 form.elements.title.value='First name';await form.onsubmit({preventDefault(){},currentTarget:form});
 form.elements.title.value='Later name';if(form.oninput)form.oninput();
 page=mount(metaServer,page.local,page.session);assert.equal(page.nodes['#wiki-metadata'].elements.title.value,'Later name');
 await page.retry.onclick();assert.equal(metaServer.writes,1);assert.equal(page.nodes['#wiki-metadata'].elements.title.value,'Later name');

 const relations=backend();relations.lost='relations';page=mount(relations,new Map(),new Map(),true);form=page.nodes['#wiki-relation-form'];
 await form.onsubmit({preventDefault(){}});assert.equal(page.retry.hidden,false);assert.match(page.nodes['#wiki-relation-status'].textContent,/结果尚未确认/);assert.equal(page.nodes['#wiki-relation-retry'].hidden,false);form.elements.target.value='next';form.elements.kind.value='prerequisite_out';form.onchange();
 page=mount(relations,page.local,page.session,true);assert.equal(page.nodes['#wiki-relation-form'].elements.target.value,'next');await page.nodes['#wiki-relation-retry'].onclick();assert.match(page.nodes['#wiki-relation-status'].textContent,/操作已保存/);
 assert.equal(relations.writes,1);assert.equal(page.nodes['#wiki-relation-form'].elements.kind.value,'prerequisite_out');
 const relationPosts=relations.requests.filter(value=>value.path.endsWith('/relations'));assert.equal(relationPosts[0].key,relationPosts[1].key);assert.equal(relationPosts[0].body,relationPosts[1].body);

 const unavailable=backend();unavailable.lost='revision';page=mount(unavailable);await page.open();page.edit('Saved before module disabled');await page.save();
 const frozen=page.context.learningStore.get('learning-wiki-request');unavailable.unavailable=true;page.edit('Draft while disabled');await page.retry.onclick();
 assert.equal(page.context.learningStore.get('learning-wiki-request').key,frozen.key);assert.equal(page.input.value,'Draft while disabled');
 const disabledError=await page.context.readResponse({ok:false,status:404,text:async()=>JSON.stringify({detail:'Wiki unavailable',module_id:'wiki'})}).catch(error=>error);
 assert.equal(disabledError.moduleId,'wiki');assert.equal(disabledError.definitelyRejected,false);
 unavailable.unavailable=false;await page.retry.onclick();assert.equal(unavailable.writes,1);assert.equal(page.input.value,'Draft while disabled');

 const stale=backend();page=mount(stale);await page.open();stale.version++;stale.revision='r2';page.edit('Local');await page.save();assert.equal(stale.writes,0);assert.equal(page.context.learningStore.get('learning-wiki-request'),null);assert.equal(page.input.value,'Local');
 console.log('Wiki: explicit reads, frozen lost-response recovery, drafts, conflicts and late saves passed');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
