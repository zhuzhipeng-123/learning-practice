const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const http = fs.readFileSync(path.join(__dirname, '../app/static/http.js'), 'utf8');
const knowledge = fs.readFileSync(path.join(__dirname, '../app/static/knowledge_editor.js'), 'utf8');
const questionId = 'question-synthetic';
const versionId = 'version-synthetic';
const slot = `learning-knowledge-${questionId}-correction`;
const pending = {key:'original-key', method:'PUT', path:`/api/versions/${versionId}/correction`,
  values:{content:'Original saved correction', sources:['https://example.org/a'], expected_id:'old-correction'}};

function node(value='') {
  let text = '';
  return {value, hidden:false, disabled:false, checked:false, readOnly:false, children:[], dataset:{},
    get textContent(){return text;}, set textContent(value){text=String(value);this.children=[];},
    append(...children){this.children.push(...children);}, replaceChildren(...children){this.children=children;},
    querySelectorAll(selector){return selector==='.knowledge-recovery' ? this.children.filter(child=>child.className==='knowledge-recovery') : [];},
    remove(){}, after(){}, addEventListener(type,handler){this[`on${type}`]=handler;}, setAttribute(){}};
}

function mount(saved=new Map([[slot, JSON.stringify(pending)]])) {
  const storage = {getItem:key=>saved.get(key) ?? null, setItem:(key,value)=>saved.set(key,value),
    removeItem:key=>saved.delete(key)};
  const root=node(); root.dataset={questionId,currentVersion:versionId};
  const status=node(), version=node(versionId); version.options=[{value:versionId}];
  version.add=option=>version.options.push(option);
  const elements = {'#knowledge-editor':root,'#knowledge-status':status,'#knowledge-version':version,
    '#knowledge-prompt':node(),'#knowledge-reference':node(),'#knowledge-category':node(),
    '#knowledge-verified':node(),'#correction-content':node(),'#correction-sources':node(),
    '#knowledge-prompt-materials':node(),'#knowledge-reference-materials':node(),
    '#knowledge-fields':node(),'#knowledge-derived':node(),'#question-heading':node(),
    '#question-metadata':node(),'#knowledge-verification-status':node(),
    '#load-knowledge':node(),'#save-knowledge':node(),'#save-correction':node()};
  root.querySelectorAll=()=>Object.values(elements);
  const document={querySelector:selector=>elements[selector] ?? null, createElement:()=>node(),
    addEventListener(){}};
  const context={document,localStorage:storage,sessionStorage:storage,
    crypto:{randomUUID:()=> 'new-key'},AbortController,setTimeout,clearTimeout,
    URLSearchParams,location:{search:''},learningMaterials:{render:()=>false}};
  context.window=context;
  vm.createContext(context);vm.runInContext(http,context);
  const requests=[];
  context.requestJSON=async (url,options={})=>{
    requests.push({url,method:options.method,key:options.headers?.['Idempotency-Key'],
      body:options.body && JSON.parse(options.body)});
    if (url.endsWith('/knowledge')) return {version_id:versionId,prompt:'Prompt',reference_text:'Reference',
      category_path:'Category',editable:false,reference_verification:{verified:false},
      reference_correction:{id:'saved-correction',content:'Original saved correction',sources:['https://example.org/a']},
      prompt_materials:[],reference_materials:[]};
    if (url===pending.path) return {id:'saved-correction',content:pending.values.content,sources:pending.values.sources};
    throw Error(`Unexpected request ${url}`);
  };
  vm.runInContext(knowledge,context);
  return {context,elements,requests,saved};
}

async function run() {
  const initial=mount();
  const initialRecovery=initial.elements['#knowledge-status'].children.find(child=>child.className==='knowledge-recovery');
  assert.ok(initialRecovery,'Reload must expose recovery before a new save');
  await initialRecovery.onclick();
  assert.equal(initial.requests[0].url,`/api/questions/${questionId}/knowledge`);
  assert.deepEqual(initial.requests[1],{url:pending.path,method:'PUT',key:pending.key,body:pending.values});
  assert.equal(initial.context.learningStore.get(slot),null);

  const edited=mount();
  await edited.elements['#load-knowledge'].onclick();
  edited.elements['#correction-content'].value='New unsaved draft';
  const recovery=edited.elements['#knowledge-status'].children.find(child=>child.className==='knowledge-recovery');
  assert.ok(recovery,'Reading the version must retain the pending recovery action');
  await recovery.onclick();
  assert.equal(edited.elements['#correction-content'].value,'New unsaved draft');
  assert.deepEqual(edited.requests.at(-1).body,pending.values);

  const afterRefresh=mount();
  await afterRefresh.elements['#load-knowledge'].onclick();
  afterRefresh.elements['#correction-content'].value='Draft kept across reload';
  afterRefresh.elements['#correction-content'].oninput?.();
  const refreshed=mount(afterRefresh.saved);
  const savedRecovery=refreshed.elements['#knowledge-status'].children.find(child=>child.className==='knowledge-recovery');
  await savedRecovery.onclick();
  assert.equal(refreshed.elements['#correction-content'].value,'Draft kept across reload');
  assert.deepEqual(refreshed.requests.at(-1).body,pending.values);
}

run().then(()=>console.log('knowledge recovery behavior passed')).catch(error=>{console.error(error);process.exitCode=1;});
