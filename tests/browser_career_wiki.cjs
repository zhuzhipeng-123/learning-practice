const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {randomUUID}=require('node:crypto');
const http=fs.readFileSync(path.join(__dirname,'../app/static/http.js'),'utf8'),script=fs.readFileSync(path.join(__dirname,'../app/plugins/career_wiki/static/links.js'),'utf8');
const clone=value=>JSON.parse(JSON.stringify(value)),settle=()=>new Promise(resolve=>setImmediate(resolve));
function held(){let resolve;const promise=new Promise(done=>resolve=done);return {promise,resolve};}
function node(tag='div'){return {tagName:tag.toUpperCase(),dataset:{},textContent:'',value:'',hidden:false,disabled:false,children:[],
 addEventListener(type,fn){this['on'+type]=fn;},replaceChildren(...items){this.children=items;this.textContent='';},append(...items){this.children.push(...items);}};}
function server(){const backend={version:1,writes:0,reads:0,requests:[],edges:[],receipts:new Map(),lost:false,unavailable:false,previewHook:null,writeHook:null,searchHooks:[]};
 backend.request=async(url,options={})=>{if(backend.unavailable)throw Object.assign(Error('Module unavailable'),{status:404,moduleId:'career_wiki',definitelyRejected:false});
  if(!options.method){backend.reads++;const value={items:[{id:'topic-a',title:'Baseline A'},{id:'topic-b',title:'Evidence B'}],page:1,page_count:1,total:2};return backend.searchHooks.length?backend.searchHooks.shift()(value):value;}
  const payload=JSON.parse(options.body),key=options.headers?.['Idempotency-Key'];backend.requests.push({url,payload,key,body:options.body});
  if(url.endsWith('/preview')){const value={selection:{source:payload.source,target:payload.target},metadata:{source_title:'Chosen claim',target_title:Object.values(payload.target)[0]},fingerprint:String(backend.version).padStart(64,'0')};if(backend.previewHook)await backend.previewHook();return value;}
  if(backend.receipts.has(key))return clone(backend.receipts.get(key));
  let result;
  if(url.endsWith('/archive')){const row=backend.edges[0];if(row.revision!==payload.expected_revision)throw Object.assign(Error('Link changed'),{status:409,definitelyRejected:true});row.revision++;row.archived=Number(payload.archived);result={link:clone(row)};}
  else if(url.endsWith('/practice'))result={url:'/practice/existing-task'};
  else {if(payload.fingerprint!==String(backend.version).padStart(64,'0'))throw Object.assign(Error('Source or target changed'),{status:409,definitelyRejected:true});let row=backend.edges.find(item=>JSON.stringify(item.target)===JSON.stringify(payload.target));if(!row){row={id:'edge-'+(backend.edges.length+1),target:payload.target,revision:1,archived:0};backend.edges.push(row);}result={link:clone(row)};}
  backend.writes++;backend.receipts.set(key,clone(result));if(backend.writeHook)await backend.writeHook();if(backend.lost){backend.lost=false;throw Error('Response lost after commit');}return result;
 };return backend;}
function mount(backend,map=new Map(),source={claim_id:'claim'},actions={}){
 const ids=['career-wiki','cw-status','cw-retry','cw-kind','cw-term','cw-search','cw-search-status','cw-targets','cw-target-pages','cw-chosen','cw-preview','cw-preview-output','cw-adopt'];const nodes=Object.fromEntries(ids.map(id=>['#'+id,node()]));nodes['#cw-kind'].value='topic';nodes['#career-wiki'].dataset.sourceKey=source?'claim:'+source.claim_id:'';
 const archive=[],practice=[],choices=[];if(actions.archive){const button=node('button');button.dataset={cwArchive:'edge-1',revision:'1',archived:'1'};archive.push(button);}if(actions.practice){const button=node('button');button.dataset={cwPractice:'edge-1',revision:'1',version:'version-now',oldBasis:actions.old?'1':'0',round:'old-round'};practice.push(button);if(actions.old){const choice=node('select');choice.dataset.cwChoice='edge-1';choices.push(choice);}}
 nodes['#career-wiki'].querySelectorAll=selector=>selector==='[data-cw-archive]'?archive:selector==='[data-cw-practice]'?practice:selector==='[data-cw-choice]'?choices:[...archive,...practice];nodes['#cw-initial']={textContent:JSON.stringify({source})};
 const storage={getItem:key=>map.get(key)??null,setItem:(key,value)=>map.set(key,value),removeItem:key=>map.delete(key)};
 const context={document:{querySelector:selector=>nodes[selector]||null,createElement:tag=>node(tag),addEventListener(){}},sessionStorage:storage,localStorage:storage,crypto:{randomUUID},URLSearchParams,AbortController,setTimeout,clearTimeout};context.window=context;context.location={assign(url){context.destination=url;}};vm.createContext(context);vm.runInContext(http,context);context.requestJSON=backend.request;vm.runInContext(script,context);
 return {nodes,map,context,archive,practice,choices,search(){return nodes['#cw-search'].onsubmit({preventDefault(){}});},choose(index=0){return nodes['#cw-targets'].children[index].children[1].onclick();},check(){return nodes['#cw-preview'].onclick();},adopt(){return nodes['#cw-adopt'].onclick();},retry(){return nodes['#cw-retry'].onclick();},editTerm(value){nodes['#cw-term'].value=value;nodes['#cw-term'].oninput();}};
}
async function main(){
 const lost=server();let page=mount(lost);assert.equal(lost.reads,0);await page.search();page.choose(0);await page.check();lost.lost=true;await page.adopt();assert.equal(lost.edges.length,1);const original=page.context.tabLearningStore.get('learning-career-wiki-request');page.choose(1);page.editTerm('A newer unsubmitted search');page=mount(lost,page.map);assert.equal(page.nodes['#cw-chosen'].textContent,'Evidence B');await page.retry();assert.equal(lost.writes,1);assert.equal(page.nodes['#cw-chosen'].textContent,'Evidence B');assert.equal(page.nodes['#cw-term'].value,'A newer unsubmitted search');assert.equal(lost.requests.at(-1).key,original.key);assert.deepEqual(lost.requests.at(-1).payload,clone(original.payload));

 const stale=server();page=mount(stale);await page.search();page.choose();await page.check();stale.version++;await page.adopt();assert.equal(stale.edges.length,0);assert.equal(page.context.tabLearningStore.get('learning-career-wiki-request'),null);assert.equal(page.nodes['#cw-chosen'].textContent,'Baseline A');await page.check();await page.adopt();assert.equal(stale.edges.length,1);

 const delayed=server(),hold=held();page=mount(delayed);await page.search();page.choose();delayed.previewHook=()=>hold.promise;const reading=page.check();await settle();page.choose(1);hold.resolve();await reading;assert.equal(page.nodes['#cw-adopt'].disabled,true);assert.equal(page.nodes['#cw-preview-output'].hidden,true);assert.equal(page.nodes['#cw-chosen'].textContent,'Evidence B');

 const lateSearch=server(),searchHold=held();page=mount(lateSearch);lateSearch.searchHooks.push(value=>searchHold.promise.then(()=>value));const oldSearch=page.search();await settle();page.editTerm('Later query');searchHold.resolve();await oldSearch;assert.equal(page.nodes['#cw-targets'].children.length,0);

 const missing=server();page=mount(missing);await page.search();page.choose();await page.check();missing.lost=true;await page.adopt();const frozen=page.context.tabLearningStore.get('learning-career-wiki-request');missing.unavailable=true;await page.retry();assert.equal(page.context.tabLearningStore.get('learning-career-wiki-request').key,frozen.key);missing.unavailable=false;await page.retry();assert.equal(missing.writes,1);

 const oldBasis=server();page=mount(oldBasis,new Map(),null,{practice:true,old:true});await page.practice[0].onclick();assert.equal(oldBasis.requests.length,0);page.choices[0].value='keep_existing';await page.practice[0].onclick();assert.equal(oldBasis.requests[0].payload.review_choice,'keep_existing');assert.equal(oldBasis.requests[0].payload.expected_round_id,'old-round');assert.equal(page.context.destination,'/practice/existing-task');

 const archived=server();archived.edges.push({id:'edge-1',revision:1,archived:0});page=mount(archived,new Map(),null,{archive:true,practice:true});archived.lost=true;await page.archive[0].onclick();assert.equal(page.nodes['#cw-retry'].hidden,false);await page.retry();assert.equal(archived.writes,1);assert.equal(page.archive[0].disabled,true);assert.equal(page.practice[0].disabled,true);assert.match(page.archive[0].textContent,/已归档/);

 const busy=server(),writeHold=held();page=mount(busy);await page.search();page.choose();await page.check();busy.writeHook=()=>writeHold.promise;const saving=page.adopt();await settle();page.choose(1);page.choose(0);writeHold.resolve();await saving;assert.equal(page.nodes['#cw-chosen'].textContent,'Baseline A');assert.equal(page.context.tabLearningStore.get('learning-career-wiki-draft:claim:claim').selected.target.topic_id,'topic-a');
 console.log('Career Wiki: exact request recovery, newer selections, stale previews, missing modules, archive and explicit old-basis practice passed');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
