(() => {
const root=document.querySelector('#career-wiki');if(!root)return;
const initial=JSON.parse(document.querySelector('#cw-initial').textContent),store=tabLearningStore;
const pendingKey='learning-career-wiki-request',draftKey='learning-career-wiki-draft:'+root.dataset.sourceKey;
const status=document.querySelector('#cw-status'),retry=document.querySelector('#cw-retry'),kind=document.querySelector('#cw-kind'),term=document.querySelector('#cw-term');
let busy=false,serial=0,sequence=0,previewSequence=0,selected=null,preview=null;
const pending=()=>store.get(pendingKey),node=(tag,text)=>{const value=document.createElement(tag);value.textContent=text;return value;};
function controls(){retry.hidden=!pending();retry.disabled=busy;for(const button of root.querySelectorAll('[data-cw-archive],[data-cw-practice]'))button.disabled=busy||!!pending()||button.dataset.saved==='true';if(!initial.source)return;document.querySelector('#cw-preview').disabled=busy||!!pending()||!selected;document.querySelector('#cw-adopt').disabled=busy||!!pending()||!preview;}
function remember(){if(!initial.source)return;store.set(draftKey,{kind:kind.value,term:term.value,selected});}
function choose(value){serial++;previewSequence++;selected=value;preview=null;document.querySelector('#cw-chosen').textContent=value?value.title:'尚未选择主题或题目';document.querySelector('#cw-preview-output').hidden=true;remember();controls();}
async function search(page=1){const own=++sequence,searchKind=kind.value;document.querySelector('#cw-search-status').textContent='正在查找…';try{
 const result=await requestJSON('/api/career/knowledge-links/targets?'+new URLSearchParams({kind:searchKind,term:term.value,page}));if(own!==sequence)return;
 const list=document.querySelector('#cw-targets');list.replaceChildren();for(const item of result.items){const block=node('li',''),title=item.title||item.prompt,button=node('button','选择'+(searchKind==='topic'?'这个主题':'这道题'));block.append(node('p',title));button.type='button';button.onclick=()=>choose({target:{[searchKind+'_id']:item.id},title});block.append(button);list.append(block);}
 const pages=document.querySelector('#cw-target-pages');pages.replaceChildren();for(const [label,number] of [['上一页',result.page-1],['下一页',result.page+1]])if(number>=1&&number<=result.page_count){const button=node('button',label);button.type='button';button.onclick=()=>search(number);pages.append(button);}
 document.querySelector('#cw-search-status').textContent='找到'+result.total+'项 · 第'+result.page+' / '+result.page_count+'页。查找不会建立关联。';
 }catch(error){if(own===sequence)document.querySelector('#cw-search-status').textContent=error.message;}}
async function check(){if(!selected||busy||pending())return;const own=++previewSequence,selection=JSON.parse(JSON.stringify(selected)),generation=serial;preview=null;controls();try{
 const value=await requestJSON('/api/career/knowledge-links/preview',{method:'POST',headers:{'Content-Type':'application/json','X-Requested-With':'learning-practice'},body:JSON.stringify({source:initial.source,target:selection.target})});
 if(own!==previewSequence||serial!==generation)return;preview=value;const output=document.querySelector('#cw-preview-output');output.textContent=value.metadata.source_title+'\n→ '+value.metadata.target_title+'\n确认后仅建立这条关联；正文仍按需查看。';output.hidden=false;status.textContent='已读取当前来源和目标，请核对后确认。';
 }catch(error){if(own===previewSequence)status.textContent=error.message;}finally{controls();}}
async function run(request){if(busy)return;busy=true;controls();status.textContent='正在保存这次明确选择…';try{
 const result=await requestJSON(request.path,{method:'POST',headers:{'Content-Type':'application/json','X-Requested-With':'learning-practice','Idempotency-Key':request.key},body:JSON.stringify(request.payload)});
 if(pending()?.key===request.key)store.remove(pendingKey);status.textContent='操作已保存。重读已存关联可查看最新列表；当前选择保留。';
 if(request.kind==='adopt'&&request.sourceKey===root.dataset.sourceKey&&request.serial===serial){preview=null;document.querySelector('#cw-preview-output').hidden=true;}
 if(request.kind==='archive')for(const button of root.querySelectorAll('[data-cw-archive],[data-cw-practice]'))if((button.dataset.cwArchive||button.dataset.cwPractice)===result.link.id){button.dataset.saved='true';if(button.dataset.cwArchive)button.textContent=(result.link.archived?'已归档':'已恢复')+'，重读列表可继续';}
 if(request.kind==='practice'&&result.url)location.assign(result.url);
 }catch(error){status.textContent=error.message;if(error.definitelyRejected){if(pending()?.key===request.key)store.remove(pendingKey);preview=null;status.textContent+=' 当前选择保留，请重新核对或重读列表。';}else status.textContent+=' 结果尚未确认，请恢复上次请求；当前选择保留。';}finally{busy=false;controls();}}
function command(action,path,payload){if(busy||pending())return;const request={kind:action,path,payload,key:crypto.randomUUID(),serial,sourceKey:root.dataset.sourceKey};store.set(pendingKey,request);return run(request);}
retry.onclick=()=>{const request=pending();if(request)return run(request);};
for(const button of root.querySelectorAll('[data-cw-archive]'))button.onclick=()=>command('archive','/api/career/knowledge-links/'+button.dataset.cwArchive+'/archive',{expected_revision:Number(button.dataset.revision),archived:button.dataset.archived==='1'});
for(const button of root.querySelectorAll('[data-cw-practice]'))button.onclick=()=>{const choice=[...root.querySelectorAll('[data-cw-choice]')].find(input=>input.dataset.cwChoice===button.dataset.cwPractice)?.value||null;if(button.dataset.oldBasis==='1'&&!choice){status.textContent='这道题已有旧依据，请明确选择保留或切换；原轮次保留。';return;}return command('practice','/api/career/knowledge-links/'+button.dataset.cwPractice+'/practice',{expected_revision:Number(button.dataset.revision),expected_version_id:button.dataset.version,review_choice:choice,expected_round_id:choice?button.dataset.round:null});};
if(initial.source){const saved=store.get(draftKey);if(saved){kind.value=saved.kind==='question'?'question':'topic';term.value=saved.term||'';selected=saved.selected||null;document.querySelector('#cw-chosen').textContent=selected?.title||'尚未选择主题或题目';}
 document.querySelector('#cw-search').onsubmit=event=>{event.preventDefault();return search();};term.addEventListener('input',()=>{sequence++;remember();});kind.addEventListener('change',()=>{sequence++;choose(null);document.querySelector('#cw-targets').replaceChildren();document.querySelector('#cw-target-pages').replaceChildren();});
 document.querySelector('#cw-preview').onclick=check;document.querySelector('#cw-adopt').onclick=()=>{if(preview)return command('adopt','/api/career/knowledge-links',{...preview.selection,fingerprint:preview.fingerprint});};
}
if(pending())status.textContent='上次请求结果尚未确认，请先恢复原请求；当前选择保留。';else if(!store.available)status.textContent='浏览器禁止存储：可正常关联，但刷新后不能保证恢复选择或未知请求。';controls();
})();
