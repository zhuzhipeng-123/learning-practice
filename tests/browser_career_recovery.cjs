const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {randomUUID,webcrypto}=require('node:crypto');
const http=fs.readFileSync(path.join(__dirname,'../app/static/http.js'),'utf8');
const script=fs.readFileSync(path.join(__dirname,'../app/plugins/career/static/career.js'),'utf8');
const settle=()=>new Promise(done=>setImmediate(done));
const held=()=>{let resolve;const promise=new Promise(done=>resolve=done);return {promise,resolve};};
const clone=value=>JSON.parse(JSON.stringify(value));
const keys=['kind','section_label','title','organization','role','period','content','sort_order'];
function node(){return {dataset:{},value:'',textContent:'',hidden:false,disabled:false,children:[],files:[],
 addEventListener(type,fn){this['on'+type]=fn;},append(...items){this.children.push(...items);},replaceChildren(...items){this.children=items;},focus(){this.focused=true;},
 setAttribute(key,value){this[key]=value;},removeAttribute(key){delete this[key];},closest(){return null;}};}
function backend(existing=true){
 const card={id:'one',revision:1,kind:'project',section_label:'项目经历',title:'Project',organization:'',role:'',period:'',content:'Original',sort_order:0};
 const server={cards:existing?[card]:[],revision:existing?1:0,receipts:new Map(),requests:[],writes:0,reads:0,lost:null,hook:null,readHooks:[],asset:null};
 server.state=()=>({profile:{revision:server.revision,current_resume_version_id:null,resume_asset_id:server.asset,resume_original_name:server.asset?'original.pdf':null},
  experiences:clone(server.cards),experience_hash:'hash-'+server.cards.map(row=>row.id+':'+row.revision).join(','),versions:[],current:null,total:0,archived:[],archive_total:0,has_unconfirmed_changes:true,page:1,page_count:1,archive_page:1,archive_page_count:1});
 server.request=async(url,options={})=>{
  if(server.unavailable)throw Object.assign(Error('Module missing'),{status:404,moduleId:'career',definitelyRejected:false});
  if(!options.method){server.reads++;if(url.includes('/resume-file/requests/')){const value=server.receipts.get(decodeURIComponent(url.split('/').at(-1)));if(!value)throw Object.assign(Error('No receipt'),{status:404});return clone(value);}
   const value=server.state();return server.readHooks.length?server.readHooks.shift()(value):value;}
  const key=options.headers['Idempotency-Key'],data=options.body?.arrayBuffer?null:JSON.parse(options.body);server.requests.push({url,key,method:options.method,body:data?options.body:'file'});
  if(server.receipts.has(key))return clone(server.receipts.get(key));
  let result,action;
  if(url.includes('/resume-file/upload')){action='upload';server.asset='asset';server.revision++;result={asset_id:'asset',original_name:'original.pdf',profile_revision:server.revision};}
  else if(url==='/api/career/experiences'){action='create';const row={...data,id:'new-'+(server.cards.length+1),revision:1};server.cards.push(row);server.revision++;result={experience:clone(row),profile_revision:server.revision};}
  else if(options.method==='PATCH'){action='update';const row=server.cards.find(item=>url.endsWith('/'+item.id));if(row.revision!==data.expected_revision)throw Object.assign(Error('Card conflict'),{status:409,definitelyRejected:true});Object.assign(row,data,{revision:row.revision+1});server.revision++;result={experience:clone(row),profile_revision:server.revision};}
  else if(url==='/api/career/resumes'){action='snapshot';if(data.expected_revision!==server.revision)throw Object.assign(Error('Snapshot conflict'),{status:409,definitelyRejected:true});server.revision++;result={version_id:'version',profile_revision:server.revision};}
  else throw Error('Unexpected URL: '+url);
  server.writes++;server.receipts.set(key,clone(result));if(server.lost===action){server.lost=null;throw Error('Response lost');}if(server.hook)await server.hook(action);return result;
 };return server;
}
function mount(server,session=new Map()){
 const allForms=[],nodes=Object.fromEntries(['career-app','career-status','career-retry','career-refresh','career-confirm','career-upload','career-default','career-file','career-current-label','career-dirty-label','career-file-saved','career-file-controls','career-file-name','career-version-list','career-version-total','career-archive-list','career-archive-total','career-versions','career-version-output','career-version-pagination','career-archive-pagination'].map(key=>['#'+key,node()]));
 const state=server.state();nodes['#career-app'].dataset={revision:String(state.profile.revision),hash:state.experience_hash,page:'1',archivePage:'1'};
 function form(row=null,slot=''){
  const result=node();result.dataset={id:row?.id||'',revision:String(row?.revision||0),slot};result.elements=Object.fromEntries(keys.map(key=>[key,node()]));
  const initial=row||{kind:slot||'custom',section_label:slot==='project'?'项目经历':slot==='internship'?'实习经历':'',sort_order:0};for(const key of keys)result.elements[key].value=String(initial[key]??'');
  const items=Object.fromEntries(['heading','status','discard','archive','compare','stored','use-latest','keep-draft','save'].map(key=>['[data-card-'+key+']',node()]));items['[data-custom-label]']=node();
  const detail=node();result.querySelector=key=>items[key]||(/\[name="(.+)"\]/.test(key)?result.elements[key.match(/\[name="(.+)"\]/)[1]]:null);result.closest=key=>key==='[data-new-kind]'&&slot?detail:null;result.remove=()=>{result.removed=true;};result.items=items;return result;
 }
 for(const row of server.cards)allForms.push(form(clone(row)));
 for(const kind of ['project','internship','custom'])allForms.push(form(null,kind));
 nodes['#career-card-template']={content:{firstElementChild:{cloneNode(){return form();}}}};
 const root=nodes['#career-app'];root.querySelectorAll=selector=>selector==='[data-career-card]'?allForms.filter(item=>!item.removed):[...allForms.flatMap(item=>Object.values(item.items)),nodes['#career-confirm'],nodes['#career-upload'],nodes['#career-default']];
 root.querySelector=()=>({append(item){allForms.push(item);}});
 const storage={getItem:key=>session.get(key)??null,setItem:(key,value)=>session.set(key,value),removeItem:key=>session.delete(key)};
 const context={document:{querySelector:key=>nodes[key]||null,createElement:()=>node(),addEventListener(){}},sessionStorage:storage,localStorage:storage,
  crypto:{randomUUID,subtle:webcrypto.subtle},AbortController,setTimeout,clearTimeout};context.window=context;
 vm.createContext(context);vm.runInContext(http,context);context.requestJSON=server.request;vm.runInContext(script,context);
 const page={nodes,session,context,forms:allForms,card:id=>allForms.find(item=>item.dataset.id===id&&!item.removed),slot:kind=>allForms.find(item=>item.dataset.slot===kind),
  edit(item,key,value){item.elements[key].value=value;item.oninput();},save(item){return item.onsubmit({preventDefault(){}});},refresh(){return nodes['#career-refresh'].onclick();}};return page;
}
async function main(){
 const first=backend();let page=mount(first);assert.equal(first.requests.length,0);assert.equal(first.reads,0);
 page.edit(page.card('one'),'content','Saved');await page.save(page.card('one'));assert.equal(first.cards[0].content,'Saved');assert.equal(first.writes,1);assert.equal(first.requests[0].method,'PATCH');

 const lost=backend();lost.lost='update';page=mount(lost);page.edit(page.card('one'),'content','Saved once');await page.save(page.card('one'));
 assert.equal(page.nodes['#career-retry'].hidden,false);page.edit(page.card('one'),'content','Later draft');page=mount(lost,page.session);await page.nodes['#career-retry'].onclick();
 assert.equal(lost.writes,1);assert.equal(page.card('one').elements.content.value,'Later draft');assert.equal(lost.requests[0].key,lost.requests[1].key);assert.equal(lost.requests[0].body,lost.requests[1].body);
 assert.match(page.card('one').items['[data-card-status]'].textContent,/未保存草稿/);

 const create=backend(false);create.lost='create';page=mount(create);page.edit(page.slot('internship'),'title','First internship');page.edit(page.slot('internship'),'content','First saved content');await page.save(page.slot('internship'));
 page.edit(page.slot('internship'),'content','Next internship draft');page=mount(create,page.session);await page.nodes['#career-retry'].onclick();assert.equal(create.writes,1);assert.equal(page.slot('internship').elements.content.value,'Next internship draft');assert.equal(create.cards.length,1);

 const conflict=backend(),a=mount(conflict),b=mount(conflict);a.edit(a.card('one'),'content','Tab A');await a.save(a.card('one'));b.edit(b.card('one'),'content','Tab B');await b.save(b.card('one'));assert.equal(conflict.cards[0].content,'Tab A');assert.equal(b.card('one').elements.content.value,'Tab B');assert.equal(b.context.tabLearningStore.get('learning-career-request'),null);
 await b.refresh();assert.equal(b.card('one').items['[data-card-compare]'].hidden,false);assert.match(b.card('one').items['[data-card-stored]'].textContent,/Tab A/);b.card('one').items['[data-card-keep-draft]'].onclick();await b.save(b.card('one'));assert.equal(conflict.cards[0].content,'Tab B');

 const delayed=backend(),hold=held();page=mount(delayed);delayed.hook=()=>hold.promise;page.edit(page.card('one'),'content','First');const old=page.save(page.card('one'));await settle();page.edit(page.card('one'),'content','Other');page.edit(page.card('one'),'content','First');delayed.cards[0].content='External later';delayed.cards[0].revision++;delayed.revision++;hold.resolve();await old;
 assert.equal(page.card('one').elements.content.value,'First');assert.equal(page.card('one').items['[data-card-compare]'].hidden,false);assert.ok(page.context.tabLearningStore.get('learning-career-draft-one'));

 const readFailure=backend();page=mount(readFailure);page.edit(page.card('one'),'content','Saved');readFailure.readHooks.push(()=>{throw Error('read failed');});await page.save(page.card('one'));await page.nodes['#career-confirm'].onclick();assert.equal(readFailure.writes,1);assert.match(page.nodes['#career-status'].textContent,/先重读/);

 const unsaved=backend();page=mount(unsaved);page.edit(page.slot('project'),'title','Not saved');await page.nodes['#career-confirm'].onclick();assert.equal(unsaved.writes,0);assert.match(page.nodes['#career-status'].textContent,/未保存/);

 const unavailable=backend();unavailable.lost='update';page=mount(unavailable);page.edit(page.card('one'),'content','Accepted');await page.save(page.card('one'));const key=page.context.tabLearningStore.get('learning-career-request').key;unavailable.unavailable=true;await page.nodes['#career-retry'].onclick();assert.equal(page.context.tabLearningStore.get('learning-career-request').key,key);unavailable.unavailable=false;await page.nodes['#career-retry'].onclick();assert.equal(unavailable.writes,1);

 const files=backend(false),bytes=Buffer.from('%PDF-1.7 synthetic');page=mount(files);page.nodes['#career-file'].files=[{name:'original.pdf',size:bytes.length,arrayBuffer:async()=>bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength)}];files.lost='upload';await page.nodes['#career-upload'].onclick();assert.equal(files.writes,1);page=mount(files,page.session);assert.equal(page.nodes['#career-file'].files.length,0);await page.nodes['#career-retry'].onclick();assert.equal(files.writes,1);assert.equal(page.nodes['#career-retry'].hidden,true);assert.equal(files.requests.filter(row=>row.body==='file').length,1);
 console.log('Career cards: frozen PATCH/create/file recovery, later drafts, two-tab comparisons, read failures and explicit snapshots passed');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
