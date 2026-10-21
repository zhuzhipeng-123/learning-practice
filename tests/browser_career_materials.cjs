const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {randomUUID}=require('node:crypto');
const http=fs.readFileSync(path.join(__dirname,'../app/static/http.js'),'utf8');
const script=fs.readFileSync(path.join(__dirname,'../app/plugins/career/static/dossier.js'),'utf8');
const clone=value=>JSON.parse(JSON.stringify(value)),settle=()=>new Promise(done=>setImmediate(done));
const held=()=>{let resolve;const promise=new Promise(done=>resolve=done);return {promise,resolve};};
function node(){return {dataset:{},value:'',textContent:'',hidden:false,disabled:false,children:[],handlers:{},
 addEventListener(type,fn){(this.handlers[type]??=[]).push(fn);},append(...items){this.children.push(...items);},prepend(...items){this.children.unshift(...items);},replaceChildren(...items){this.children=items;},focus(){this.focused=true;},
 setAttribute(key,value){this[key]=value;},closest(){return null;},querySelector(){return null;}};}
const fields={claim:['origin','title','claim_text','contribution','metric_definition','evidence_state','missing_items'],evidence:['kind','title','excerpt','locator','url','commit_hash','limitations'],jd:['title','organization','source_url','body_text'],focus:['directions']};
function backend(existing=false){
 const server={profile:1,claims:[],evidence:[],jobs:[],focus:[],receipts:new Map(),requests:[],writes:0,reads:0,lost:null,hook:null,readHook:null,unavailable:false};
 const base={id:'claim-one',resume_version_id:'resume-one',revision:1,title:'Synthetic claim',origin:'confirmed_text',claim_text:'Exact source',source_span:{start:0,end:12,quote:'Exact source'},contribution:'',metric_definition:'',missing_items:'',evidence_state:'needs_evidence',archived:0,created_at:'2026-10-20',updated_at:'2026-10-20',evidence_count:0};
 if(existing)server.claims.push(base);
 server.state=()=>({resume_version_id:'resume-one',claims:clone(server.claims),claim_total:server.claims.length,page:1,page_count:1,archived:false,jd_versions:clone(server.jobs),jd_page:1,jd_page_count:1,jd_total:server.jobs.length,current_jd_version_id:server.jobs.at(-1)?.id||null,directions:clone(server.focus),profile_revision:server.profile});
 server.detail=()=>({claim:clone(server.claims[0]),evidence:clone(server.evidence),page:1,page_count:1,archived:false,total:server.evidence.length});
 function conflict(){return Object.assign(Error('Observed revision changed'),{status:409,definitelyRejected:true});}
 server.request=async(url,options={})=>{
  if(server.unavailable)throw Object.assign(Error('Module unavailable'),{status:404,definitelyRejected:false});
  if(!options.method){server.reads++;if(server.readHook){const fn=server.readHook;server.readHook=null;return fn();}if(url.startsWith('/api/career/jd/'))return clone(server.jobs.find(row=>url.endsWith('/'+row.id)));return url.includes('/claims/')?server.detail():server.state();}
  const input=JSON.parse(options.body),key=options.headers['Idempotency-Key'];server.requests.push({url,key,method:options.method,body:options.body});if(server.receipts.has(key))return clone(server.receipts.get(key));
  let result,kind;
  if(url==='/api/career/jd'){kind='jd';if(input.expected_revision!==server.profile)throw conflict();server.profile++;const jd={...input,id:'jd-'+server.jobs.length,created_at:'2026-10-20'};server.jobs.push(jd);result={jd,profile_revision:server.profile};}
  else if(url==='/api/career/focus'){kind='focus';if(input.expected_revision!==server.profile)throw conflict();server.focus=input.directions;result={directions:clone(server.focus),profile_revision:++server.profile};}
  else if(url==='/api/career/claims'){kind='claim';const row={...base,...input,id:'claim-'+(server.claims.length+1)};server.claims.push(row);result={claim:clone(row)};}
  else if(options.method==='PATCH'){kind='claim';const row=server.claims[0];if(input.expected_revision!==row.revision)throw conflict();Object.assign(row,input,{revision:row.revision+1});result={claim:clone(row)};}
  else if(url.endsWith('/evidence')){kind='evidence';const claim=server.claims[0];if(input.expected_claim_revision!==claim.revision)throw conflict();const row={...input,id:'evidence-'+(server.evidence.length+1),claim_id:claim.id,archived:0};server.evidence.push(row);claim.revision++;claim.evidence_count++;result={evidence:clone(row),claim_revision:claim.revision};}
  else throw Error('Unexpected URL '+url);
  server.writes++;server.receipts.set(key,clone(result));if(server.lost===kind){server.lost=null;throw Error('Response lost');}if(server.hook)await server.hook(kind);return result;
 };return server;
}
function mount(server,session=new Map(),{existing=false,claimForm=true}={}){
 const nodes=Object.fromEntries(['dossier-app','dossier-status','dossier-retry','dossier-refresh','dossier-jobs','dossier-selection-count','evidence-replace-label'].map(key=>['#'+key,node()]));
 const root=nodes['#dossier-app'];root.dataset={version:'resume-one',profileRevision:String(server.profile),claim:existing?'claim-one':'',claimRevision:existing?String(server.claims[0].revision):'0'};
 const frozen={id:'resume-one',experiences:[{id:'experience',title:'Synthetic project',content:'Exact source',content_span:{start:0,end:12}}]};
 nodes['#dossier-initial']={textContent:JSON.stringify({frozen,detail:existing?server.detail():null,state:server.state()})};
 const forms=[];
 function form(kind){const result=node();result.dataset.dossierForm=kind;result.elements=Object.fromEntries(fields[kind].map(name=>[name,node()]));const initial=kind==='claim'&&existing?server.claims[0]:{origin:'confirmed_text',evidence_state:'needs_evidence',kind:'test'};for(const key of fields[kind])result.elements[key].value=initial[key]||'';
  const items=Object.fromEntries(['discard-draft','form-status','form-compare','current-content','use-current','keep-current'].map(key=>['[data-'+key+']',node()]));items['[data-form-compare]'].querySelector=key=>items[key];result.querySelector=key=>items[key];result.items=items;forms.push(result);nodes['#'+kind+'-form']=result;return result;}
 if(claimForm){form('claim');for(const key of ['claim-experience','claim-source-text','claim-source','claim-quote-label','claim-use-quote'])nodes['#'+key]=node();nodes['#claim-experience'].value='experience';}
 if(existing)form('evidence');form('jd');form('focus');root.querySelectorAll=selector=>selector==='[data-dossier-form]'?forms:[];
 const storage={getItem:key=>session.get(key)??null,setItem:(key,value)=>session.set(key,value),removeItem:key=>session.delete(key)};
 const context={document:{querySelector:key=>nodes[key]||null,createElement:()=>node(),addEventListener(){}},sessionStorage:storage,localStorage:storage,crypto:{randomUUID},URLSearchParams,AbortController,setTimeout,clearTimeout};context.window=context;
 vm.createContext(context);vm.runInContext(http,context);context.requestJSON=server.request;vm.runInContext(script,context);
 return {nodes,session,context,form:kind=>nodes['#'+kind+'-form'],edit(kind,key,value){const form=this.form(kind);form.elements[key].value=value;for(const fn of form.handlers.input||[])fn();},save(kind){return this.form(kind).onsubmit({preventDefault(){}});},refresh(){return nodes['#dossier-refresh'].onclick();}};
}
async function main(){
 const lost=backend();let page=mount(lost);assert.equal(lost.reads,0);page.edit('jd','title','Saved JD');page.edit('jd','body_text','Saved body');lost.lost='jd';await page.save('jd');page.edit('jd','body_text','Later unsubmitted body');page=mount(lost,page.session);await page.nodes['#dossier-retry'].onclick();
 assert.equal(lost.writes,1);assert.equal(page.form('jd').elements.body_text.value,'Later unsubmitted body');assert.equal(lost.requests[0].key,lost.requests[1].key);assert.equal(lost.requests[0].body,lost.requests[1].body);

 const twotabs=backend(),a=mount(twotabs),b=mount(twotabs);a.edit('focus','directions','Agent');await a.save('focus');b.edit('focus','directions','RAG');await b.save('focus');assert.deepEqual(twotabs.focus,['Agent']);assert.equal(b.form('focus').elements.directions.value,'RAG');await b.refresh();assert.equal(b.form('focus').items['[data-form-compare]'].hidden,false);assert.equal(b.form('focus')._observed,1);b.form('focus').items['[data-keep-current]'].onclick();await b.save('focus');assert.deepEqual(twotabs.focus,['RAG']);

 const create=backend();create.lost='claim';page=mount(create);page.edit('claim','title','Saved claim');await page.save('claim');page.edit('claim','claim_text','Next claim draft');page=mount(create,page.session);await page.nodes['#dossier-retry'].onclick();assert.equal(create.writes,1);assert.equal(create.claims.length,1);assert.equal(page.form('claim').elements.claim_text.value,'Next claim draft');assert.equal(JSON.parse(create.requests[0].body).source_span.quote,'Exact source');

 const delayed=backend(true),hold=held();page=mount(delayed,new Map(),{existing:true});delayed.hook=()=>hold.promise;page.edit('claim','claim_text','First');const pending=page.save('claim');await settle();page.edit('claim','claim_text','Other');page.edit('claim','claim_text','First');delayed.claims[0].claim_text='External later';delayed.claims[0].revision++;hold.resolve();await pending;assert.equal(page.form('claim').elements.claim_text.value,'First');assert.equal(page.form('claim').items['[data-form-compare]'].hidden,false);assert.ok(page.context.tabLearningStore.get('learning-career-material-draft-claim-claim-one'));assert.match(page.form('claim').items['[data-current-content]'].textContent,/External later/);assert.ok(!page.form('claim').items['[data-current-content]'].textContent.includes('claim-one'));

 const evidence=backend(true);evidence.lost='evidence';page=mount(evidence,new Map(),{existing:true});page.edit('evidence','title','Regression');page.edit('evidence','excerpt','Saved evidence');await page.save('evidence');page.edit('evidence','excerpt','Next evidence draft');page=mount(evidence,page.session,{existing:true});await page.nodes['#dossier-retry'].onclick();assert.equal(evidence.writes,1);assert.equal(page.form('evidence').elements.excerpt.value,'Next evidence draft');

 const readFailure=backend();page=mount(readFailure);readFailure.readHook=()=>{throw Error('read failed');};page.edit('jd','title','Saved');page.edit('jd','body_text','Body');await page.save('jd');const count=readFailure.writes;await page.save('focus');assert.equal(readFailure.writes,count);assert.match(page.nodes['#dossier-status'].textContent,/重读/);

 const missing=backend();missing.lost='jd';page=mount(missing);page.edit('jd','title','JD');page.edit('jd','body_text','Body');await page.save('jd');const key=page.context.tabLearningStore.get('learning-career-material-request').key;missing.unavailable=true;await page.nodes['#dossier-retry'].onclick();assert.equal(page.context.tabLearningStore.get('learning-career-material-request').key,key);missing.unavailable=false;await page.nodes['#dossier-retry'].onclick();assert.equal(missing.writes,1);
 console.log('Career materials: immutable request recovery, later/same-text drafts, independent forms, explicit CAS comparison and missing-module recovery passed');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
