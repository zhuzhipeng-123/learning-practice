(() => {
const root=document.querySelector('#wiki-app'); if(!root)return;
const topic=root.dataset.topic, status=document.querySelector('#wiki-status'), retry=document.querySelector('#wiki-retry');
const pendingKey='learning-wiki-request', draftKey=`learning-wiki-draft-${topic}`;
const body=document.querySelector('#wiki-body'), editor=document.querySelector('#wiki-editor');
const output=document.querySelector('#wiki-note-output'), citationList=document.querySelector('#wiki-citations');
let current={version:Number(root.dataset.version),current_revision_id:root.dataset.revision};
let citations=[],loaded=false,busy=false,editSerial=Number(tabLearningStore.get(draftKey+'-serial')||0),readSerial=0,preview=null;
const savedDraft=tabLearningStore.get(draftKey);
if(body && savedDraft){body.value=savedDraft.body_text||'';citations=savedDraft.citations||[];}
function draft(){return {body_text:body?.value||'',citations:citations.map(value=>({...value}))};}
function remember(){editSerial++;tabLearningStore.set(draftKey+'-serial',editSerial);tabLearningStore.set(draftKey,draft());}
body?.addEventListener('input',remember);
function pending(){return learningStore.get(pendingKey);}
function clear(key){if(pending()?.key===key)learningStore.remove(pendingKey);}
function relationStatus(){const output=document.querySelector('#wiki-relation-status');if(output)output.textContent=status.textContent;}
function controls(){retry.hidden=!pending();retry.disabled=busy;const relationRetry=document.querySelector('#wiki-relation-retry');if(relationRetry){relationRetry.hidden=pending()?.kind!=='relation';relationRetry.disabled=busy;}const save=document.querySelector('#wiki-save');if(save)save.disabled=busy||!loaded;}
function renderCitations(){
  if(!citationList)return;citationList.replaceChildren();
  citations.forEach((value,index)=>{const li=document.createElement('li');li.textContent=value.label+' · '+({'url':'外链','source':'来源','question_version':'冻结题目版本'}[value.kind]||'引用');
    const remove=document.createElement('button');remove.type='button';remove.textContent='移除引用';remove.onclick=()=>{citations.splice(index,1);remember();renderCitations();};li.append(remove);citationList.append(li);});
}
function readCitations(values){const target=document.querySelector('#wiki-citation-read');target.replaceChildren();for(const value of values){
  const li=document.createElement('li'),node=document.createElement(value.href?'a':'span');node.textContent=value.label+(value.newer_version?'（已有新版，引用仍冻结）':'');
  if(value.href){node.href=value.href;node.target='_blank';node.rel='noopener noreferrer';}li.append(node);target.append(li);}}
async function refreshMetadata(){const serial=++readSerial;const value=await requestJSON(`/api/wiki/topics/${encodeURIComponent(topic)}`);if(serial!==readSerial)return null;current=value;root.dataset.version=String(value.version);root.dataset.revision=value.current_revision_id;return value;}
async function apply(request,result){
  if(request.kind==='reveal' && request.topic===topic){
    renderModelText(output,result.body_text);output.hidden=false;readCitations(result.citations);
    current={version:result.topic_version,current_revision_id:result.revision_id};loaded=true;
    if(!tabLearningStore.get(draftKey)){body.value=result.body_text;citations=result.citations.map(value=>({kind:value.kind,target:value.target,label:value.label}));}
    renderCitations();if(request.edit)editor.hidden=false;
    status.textContent='已按冻结修订读取笔记，相关题曝光时间：'+result.exposed_at+'。当前草稿保留。';
  } else if(request.kind==='revision' && request.topic===topic){
    const existing=tabLearningStore.get(draftKey);
    if(request.serial===editSerial && existing && JSON.stringify(existing)===JSON.stringify(request.valuesDraft))tabLearningStore.remove(draftKey);
    current=result;loaded=true;
    status.textContent='笔记已保存。后来输入的内容仍是草稿。';
    try{const latest=await refreshMetadata();if(latest && (latest.version!==result.version || latest.current_revision_id!==result.current_revision_id)){
      loaded=false;status.textContent+=' 此后主题又有更新，请重读并比较后再保存。';}}
    catch(error){loaded=false;status.textContent+=' 读取当前版本失败，请重读后再继续。';}
  } else if(request.kind==='start'){
    location.assign(result.url);
  } else if(request.kind==='preview'){
    preview=result;learningStore.set('learning-wiki-preview',{key:result.preview_key});showPreview();status.textContent='已冻结完整归类预览；尚未采用。';
  } else {
    if(request.kind==='adopt' && learningStore.get('learning-wiki-preview')?.key===request.values.preview_key){learningStore.remove('learning-wiki-preview');preview=null;document.querySelector('#wiki-classification').hidden=true;}
    if(request.formKey && tabLearningStore.get(request.formKey+'-serial')===request.formSerial)tabLearningStore.remove(request.formKey);
    status.textContent='操作已保存。请刷新列表查看当前结果；当前标签页草稿保留。';
    if(result.id){const link=document.createElement('a');link.href='/wiki?topic_id='+encodeURIComponent(result.id);link.textContent=' 打开保存的主题';status.append(link);}
    if(request.topic===topic && topic)loaded=false;
  }
}
async function run(request){
  if(busy)return;busy=true;controls();status.textContent='正在处理，请稍候…';if(request.kind==='relation')relationStatus();
  try{const result=await requestJSON(request.path,{method:'POST',headers:{'Content-Type':'application/json','X-Requested-With':'learning-practice','Idempotency-Key':request.key},body:JSON.stringify(request.values)});
    clear(request.key);await apply(request,result);
  }catch(error){status.textContent=error.message;
    if(error.definitelyRejected){clear(request.key);if(error.status===409)loaded=false;status.textContent+=' 本次没有保存，请重读当前版本并比较；草稿保留。';}
    else status.textContent+=' 结果尚未确认，请恢复上次请求；后来输入仍保留。';
  }finally{busy=false;controls();if(request.kind==='relation')relationStatus();}
}
function command(kind,path,values,extra={}){
  if(busy){status.textContent='当前请求仍在处理；输入已保留，请等待结果。';if(kind==='relation')relationStatus();return;}
  if(pending()){status.textContent='上次请求结果尚未确认，请先恢复；新草稿已保留。';controls();if(kind==='relation')relationStatus();return;}
  const request={kind,path,values,key:crypto.randomUUID(),topic,serial:editSerial,valuesDraft:draft(),...extra};learningStore.set(pendingKey,request);return run(request);
}
retry.onclick=()=>{const request=pending();if(request)return run(request);};
document.querySelector('#wiki-relation-retry')?.addEventListener('click',()=>{const request=pending();if(request?.kind==='relation')return run(request);});
async function reveal(edit=false,refresh=false){
  if(!topic)return;if(pending()){status.textContent='请先恢复上次请求，草稿保留。';controls();return;}
  if(refresh){try{await refreshMetadata();}catch(error){status.textContent=error.message;return;}}
  return command('reveal',`/api/wiki/topics/${encodeURIComponent(topic)}/reveal`,{expected_topic_version:current.version,expected_revision_id:current.current_revision_id},{edit});
}
document.querySelector('#wiki-reveal')?.addEventListener('click',()=>reveal());
document.querySelector('#wiki-edit')?.addEventListener('click',()=>reveal(true));
document.querySelector('#wiki-note-refresh')?.addEventListener('click',()=>reveal(true,true));
editor?.addEventListener('submit',event=>{event.preventDefault();if(!loaded){status.textContent='请先显式读取当前笔记再保存；草稿保留。';return;}
  return command('revision',`/api/wiki/topics/${encodeURIComponent(topic)}/revision`,{...draft(),expected_topic_version:current.version,expected_revision_id:current.current_revision_id});});
function addCitation(value){if(citations.length>=100){status.textContent='一份笔记最多100条引用。';return;}if(!citations.some(row=>row.kind===value.kind && row.target===value.target)){citations.push(value);remember();renderCitations();}}
document.querySelector('#wiki-add-url')?.addEventListener('click',()=>{const input=document.querySelector('#wiki-url'),label=document.querySelector('#wiki-url-label');addCitation({kind:'url',target:input.value,label:label.value||input.value});});
document.querySelector('#wiki-add-source')?.addEventListener('click',()=>{const input=document.querySelector('#wiki-source');if(input.value)addCitation({kind:'source',target:input.value,label:input.options[input.selectedIndex].text});});
for(const card of document.querySelectorAll('.wiki-card')){
  card.querySelector('[data-wiki-start]').onclick=()=>{const choice=card.querySelector('[data-wiki-choice]')?.value||null;
    return command('start',`/api/wiki/questions/${encodeURIComponent(card.dataset.question)}/start`,{expected_version_id:card.dataset.version,review_choice:choice,expected_round_id:card.dataset.round||null});};
  card.querySelector('[data-wiki-cite]')?.addEventListener('click',async()=>{
    if(!loaded){await reveal(true);if(!loaded)return;}editor.hidden=false;addCitation({kind:'question_version',target:card.dataset.version,label:card.querySelector('h3').textContent.slice(0,200)});status.textContent='题目版本已加入笔记草稿，保存后生效。';});
  card.querySelector('[data-wiki-link]')?.addEventListener('click',()=>command('link',`/api/wiki/topics/${encodeURIComponent(topic)}/links`,{question_id:card.dataset.question,expected_version:current.version,active:card.querySelector('[data-wiki-link]').dataset.active==='1'}));
}
let questionSearch={page:1,page_count:1,term:''},searchSerial=0;
async function searchQuestions(page=1){
 const serial=++searchSerial;
 try{const value=await requestJSON(`/api/wiki/questions?term=${encodeURIComponent(document.querySelector('#wiki-question-term').value)}&page=${page}`);
 if(serial!==searchSerial)return;questionSearch=value;
 document.querySelector('#wiki-question-search-summary').textContent=`找到 ${value.total} 题，第 ${value.page} / ${value.page_count} 页。`;
 const list=document.querySelector('#wiki-question-options');list.replaceChildren();
 for(const item of value.items){const li=document.createElement('li'),text=document.createElement('span');text.textContent=item.prompt+' · '+item.category_path;li.append(text);
 const link=document.createElement('button');link.textContent='关联本主题';link.onclick=()=>command('link',`/api/wiki/topics/${encodeURIComponent(topic)}/links`,{question_id:item.id,expected_version:current.version,active:true});
 const cite=document.createElement('button');cite.textContent='引用此版本';cite.onclick=async()=>{if(!loaded){await reveal(true);if(!loaded)return;}editor.hidden=false;addCitation({kind:'question_version',target:item.version_id,label:item.prompt.slice(0,200)});};li.append(link,cite);list.append(li);}
 document.querySelector('#wiki-search-previous').hidden=value.page<=1;document.querySelector('#wiki-search-next').hidden=value.page>=value.page_count;
 }catch(error){status.textContent=error.message;}
}
document.querySelector('#wiki-question-search')?.addEventListener('submit',event=>{event.preventDefault();return searchQuestions();});
document.querySelector('#wiki-search-previous')?.addEventListener('click',()=>searchQuestions(questionSearch.page-1));
document.querySelector('#wiki-search-next')?.addEventListener('click',()=>searchQuestions(questionSearch.page+1));
function watchForm(form,key,values){
 if(!form)return ()=>({});
 const saved=tabLearningStore.get(key);
 if(saved)for(const [name,value] of Object.entries(saved)){const input=form.elements[name];if(input){if(typeof value==='boolean')input.checked=value;else input.value=value??'';}}
 const rememberForm=()=>{tabLearningStore.set(key,values(form));tabLearningStore.set(key+'-serial',Number(tabLearningStore.get(key+'-serial')||0)+1);};
 form.addEventListener('input',rememberForm);form.addEventListener('change',rememberForm);
 return ()=>{rememberForm();return {formKey:key,formSerial:tabLearningStore.get(key+'-serial')};};
}
const create=document.querySelector('#wiki-create');
const createValues=form=>({title:form.elements.title.value,parent_id:form.elements.parent_id.value||null});
const rememberCreate=watchForm(create,'learning-wiki-create',createValues);
create.onsubmit=event=>{event.preventDefault();return command('create','/api/wiki/topics',createValues(create),rememberCreate());};
const metadata=document.querySelector('#wiki-metadata');
const metadataValues=form=>({title:form.elements.title.value,parent_id:form.elements.parent_id.value||null,sort_order:Number(form.elements.sort_order.value),archived:form.elements.archived.checked});
const rememberMetadata=watchForm(metadata,`learning-wiki-metadata-${topic}`,metadataValues);
metadata?.addEventListener('submit',event=>{event.preventDefault();return command('metadata',`/api/wiki/topics/${encodeURIComponent(topic)}/metadata`,{...metadataValues(metadata),expected_version:current.version},rememberMetadata());});
const relationForm=document.querySelector('#wiki-relation-form');
const relationValues=form=>({target:form.elements.target.value,kind:form.elements.kind.value});
const rememberRelation=watchForm(relationForm,`learning-wiki-relation-${topic}`,relationValues);
relationForm?.addEventListener('submit',event=>{
 event.preventDefault();const target=relationForm.elements.target,kind=relationForm.elements.kind.value;
 if(!target.value){status.textContent='请选择目标主题。';relationStatus();return;}
 const reverse=kind==='prerequisite_in',targetVersion=Number(target.options[target.selectedIndex].dataset.version);
 return command('relation',`/api/wiki/topics/${encodeURIComponent(reverse?target.value:topic)}/relations`,{
  to_topic_id:reverse?topic:target.value,kind:kind==='related'?'related':'prerequisite',
  expected_from_version:reverse?targetVersion:current.version,expected_to_version:reverse?current.version:targetVersion,active:true},rememberRelation());
});
let relationRead=0;
document.querySelector('#wiki-relation-refresh')?.addEventListener('click',async()=>{
 const target=relationForm.elements.target,selected=target.value,serial=++relationRead;if(!selected){status.textContent='请先选择目标主题。';relationStatus();return;}
 try{const [first,second]=await Promise.all([requestJSON(`/api/wiki/topics/${encodeURIComponent(topic)}`),requestJSON(`/api/wiki/topics/${encodeURIComponent(selected)}`)]);
 if(serial!==relationRead||target.value!==selected)return;
 if(current.version!==first.version)loaded=false;current=first;root.dataset.version=String(first.version);root.dataset.revision=first.current_revision_id;
 target.options[target.selectedIndex].dataset.version=String(second.version);status.textContent='已重读两端版本，当前选择与草稿保留；可以核对后保存关系。';controls();relationStatus();
 }catch(error){status.textContent=error.message;relationStatus();}
});
for(const button of document.querySelectorAll('[data-remove-relation]'))button.onclick=()=>command('relation',`/api/wiki/topics/${encodeURIComponent(button.dataset.from)}/relations`,{
 to_topic_id:button.dataset.to,kind:button.dataset.kind,active:false,
 expected_from_version:button.dataset.from===topic?current.version:Number(button.dataset.fromVersion),
 expected_to_version:button.dataset.to===topic?current.version:Number(button.dataset.toVersion)});
function showPreview(){
  document.querySelector('#wiki-classification').hidden=false;
  document.querySelector('#wiki-classification-summary').textContent=`完整冻结 ${preview.total} 题，第 ${preview.page} / ${preview.page_count} 页。采用处理整个集合。`;
  const list=document.querySelector('#wiki-classification-items');list.replaceChildren();
  for(const item of preview.items||[]){const li=document.createElement('li');li.textContent=(item.prompt||item.category_path||'题目')+' · '+(item.target_title||item.target_path||'待归类');list.append(li);}
  document.querySelector('#wiki-preview-previous').hidden=preview.page<=1;document.querySelector('#wiki-preview-next').hidden=preview.page>=preview.page_count;
}
document.querySelector('#wiki-classify').onclick=()=>command('preview','/api/wiki/classification/preview',{});
const restorePreview=document.querySelector('#wiki-restore-preview');
if(restorePreview){restorePreview.hidden=!learningStore.get('learning-wiki-preview');restorePreview.onclick=async()=>{
 try{const saved=learningStore.get('learning-wiki-preview');if(saved){preview=await requestJSON(`/api/wiki/classification/preview?request_key=${encodeURIComponent(saved.key)}`);showPreview();status.textContent='已读取上次冻结预览，尚未重新采用。';}}
 catch(error){status.textContent=error.message;}};}
async function previewPage(delta){try{preview=await requestJSON(`/api/wiki/classification/preview?request_key=${encodeURIComponent(preview.preview_key)}&page=${preview.page+delta}`);showPreview();}catch(error){status.textContent=error.message;}}
document.querySelector('#wiki-preview-previous').onclick=()=>previewPage(-1);document.querySelector('#wiki-preview-next').onclick=()=>previewPage(1);
document.querySelector('#wiki-adopt').onclick=()=>{if(preview)return command('adopt','/api/wiki/classification/adopt',{preview_key:preview.preview_key,fingerprint:preview.fingerprint});};
renderCitations();controls();if(pending()){status.textContent='上次请求结果尚未确认，可恢复原请求；刷新不会自动阅读正文。';if(pending().kind==='relation')relationStatus();}
})();
