const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const http=fs.readFileSync('app/static/http.js','utf8'),practice=fs.readFileSync('app/static/practice.js','utf8');
function open(status) {
 const values=new Map([['learning-draft-audit',JSON.stringify('old answer')]]),panels=[];
 const node=()=>({dataset:{},textContent:'',value:'',disabled:false,children:[],setAttribute(){},addEventListener(){},append(...x){this.children.push(...x)},after(){},before(x){panels.push(x)},remove(){this.removed=true}});
 const card=node();card.dataset={taskId:'audit',questionId:'q',questionVersion:'v',taskStatus:status,questionType:'theory'};
 const result=node(),question=node();
 const storage={getItem:k=>values.get(k)||null,setItem:(k,v)=>values.set(k,v),removeItem:k=>values.delete(k)};
 const elements={'[data-task-id]':card,'#result':result,'#question-content':question};
 const document={querySelector:s=>elements[s]||null,querySelectorAll:()=>[],createElement:node,addEventListener(type,handler){if(type==='input')this.oninput=handler;}};
 const context={document,localStorage:storage,sessionStorage:{getItem:()=>null,removeItem(){}},setTimeout,clearTimeout,AbortController,
 location:{reload(){}},learningMaterials:{render(){},showLoadFailure(){}}};context.window=context;
 vm.createContext(context);vm.runInContext(http,context);context.requestJSON=async()=>({materials:[]});vm.runInContext(practice,context);
 return {context,panels};
}
const cancelled=open('cancelled');assert.equal(cancelled.panels.length,1);
assert.equal(cancelled.context.learningStore.get('learning-draft-audit'),'old answer');
const completed=open('completed');assert.equal(completed.panels.length,1);
completed.context.learningStore.set('learning-draft-audit','new answer from another tab');
completed.panels[0].children[1].onclick();
assert.equal(completed.context.learningStore.get('learning-draft-audit'),'new answer from another tab');
console.log('Cancelled task drafts remain accessible; stale manual clearing preserves newer shared drafts');
// Text entered before the practice script binds must win over an older stored draft.
const early={value:'typed before binding',defaultValue:'',closest:()=>null,after(){},addEventListener(){}};
completed.context.learningStore.set('early-typing','older shared draft');
completed.context.bindDraft(early,'early-typing');
assert.equal(early.value,'typed before binding');
assert.equal(completed.context.learningStore.get('early-typing'),'typed before binding');
const beforePageScript={dataset:{draftKey:'learning-draft-before-page-script'},value:'input before practice script loaded'};
completed.context.document.oninput({target:beforePageScript});
assert.equal(completed.context.learningStore.get(beforePageScript.dataset.draftKey),beforePageScript.value);
