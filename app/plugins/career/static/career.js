(() => {
const root=document.querySelector('#career-app');if(!root)return;
const output=document.querySelector('#career-status'),retry=document.querySelector('#career-retry');
const pendingKey='learning-career-request',fields=['kind','section_label','title','organization','role','period','content','sort_order'];
let busy=false,metadataReady=true,readSerial=0;
const forms=()=>Array.from(root.querySelectorAll('[data-career-card]')).filter(form=>!form.closest('template'));
const pending=()=>tabLearningStore.get(pendingKey);
const keyFor=form=>'learning-career-draft-'+(form.dataset.id||'new-'+form.dataset.slot);
const serialFor=form=>Number(tabLearningStore.get(keyFor(form)+'-serial')||0);
function values(form){return Object.fromEntries(fields.map(key=>[key,key==='sort_order'?Number(form.elements[key].value):form.elements[key].value]));}
function fill(form,value){for(const key of fields)form.elements[key].value=value[key]??(key==='sort_order'?0:'');}
function blank(kind){return {kind,section_label:{project:'项目经历',internship:'实习经历',custom:''}[kind],title:'',organization:'',role:'',period:'',content:'',sort_order:0};}
function mark(form){form.dataset.dirty=String(!!tabLearningStore.get(keyFor(form)));form.querySelector('[data-card-discard]').hidden=form.dataset.dirty!=='true';}
function remember(form){const key=keyFor(form);tabLearningStore.set(key+'-serial',serialFor(form)+1);tabLearningStore.set(key,values(form));mark(form);}
function controls(){retry.hidden=!pending();retry.disabled=busy;for(const button of root.querySelectorAll('[data-card-save],[data-card-archive],[data-card-discard],#career-confirm,#career-upload,#career-default'))button.disabled=busy;}
function clearPending(key){if(pending()?.key===key)tabLearningStore.remove(pendingKey);}
function changed(form){return !!tabLearningStore.get(keyFor(form));}
function showComparison(form,row){form._server=row;form.querySelector('[data-card-stored]').textContent=row.title+'\n'+row.content;form.querySelector('[data-card-compare]').hidden=false;}
function bindForm(form){
  form._baseline=values(form);
  const draft=tabLearningStore.get(keyFor(form));if(draft){fill(form,draft);form.closest('[data-new-kind]')?.setAttribute('open','');form.querySelector('[data-card-status]').textContent='已恢复当前标签页的未保存草稿。';}
  form.addEventListener('input',()=>{remember(form);form.querySelector('[data-card-status]').textContent=tabLearningStore.available?'修改保存在当前标签页，尚未保存。':'浏览器禁止存储，刷新前请另存文字。';});
  form.querySelector('[data-card-discard]').onclick=()=>{fill(form,form._baseline);tabLearningStore.remove(keyFor(form));tabLearningStore.set(keyFor(form)+'-serial',serialFor(form)+1);mark(form);};
  form.querySelector('[data-card-use-latest]').onclick=()=>{const row=form._server;if(!row)return;fill(form,row);form._baseline=values(form);form.dataset.revision=String(row.revision);tabLearningStore.remove(keyFor(form));tabLearningStore.set(keyFor(form)+'-serial',serialFor(form)+1);form.querySelector('[data-card-compare]').hidden=true;mark(form);};
  form.querySelector('[data-card-keep-draft]').onclick=()=>{const row=form._server;if(!row)return;form.dataset.revision=String(row.revision);form._baseline=Object.fromEntries(fields.map(key=>[key,row[key]]));remember(form);form.querySelector('[data-card-compare]').hidden=true;form.querySelector('[data-card-status]').textContent='草稿保留，已明确采用当前修订作为下次保存依据。';};
  form.onsubmit=event=>{event.preventDefault();const data=values(form),id=form.dataset.id;
    return command('save',id?`/api/career/experiences/${encodeURIComponent(id)}`:'/api/career/experiences',
      id?{...data,expected_revision:Number(form.dataset.revision)}:data,id?'PATCH':'POST',
      {formKey:keyFor(form),formSerial:serialFor(form),formValues:data,newSlot:form.dataset.slot||null});};
  form.querySelector('[data-card-archive]').onclick=()=>{if(changed(form)){output.textContent='请先保存或放弃这段未保存修改，再归档。';return;}
    return command('archive',`/api/career/experiences/${encodeURIComponent(form.dataset.id)}/archive`,{expected_revision:Number(form.dataset.revision),archived:true});};
  mark(form);
}
function makeCard(row){const form=document.querySelector('#career-card-template').content.firstElementChild.cloneNode(true);form.dataset.id=row.id;form.dataset.revision=String(row.revision);form.dataset.slot='';fill(form,row);form.querySelector('[data-custom-label]').hidden=row.kind!=='custom';form.querySelector('[data-card-heading]').textContent=row.title;form.querySelector('[data-card-archive]').hidden=false;form.querySelector('[data-card-status]').textContent='已保存；修改后只影响下一版。';bindForm(form);return form;}
function button(text,attribute,value){const node=document.createElement('button');node.type='button';node.textContent=text;node.setAttribute(attribute,value);return node;}
function pagination(target,page,count,url){target.replaceChildren();if(page>1){const previous=document.createElement('a');previous.href=url(page-1);previous.textContent='上一页';target.append(previous);}const label=document.createElement('span');label.textContent=`第${page} / ${count}页`;target.append(label);if(page<count){const next=document.createElement('a');next.href=url(page+1);next.textContent='下一页';target.append(next);}}
function renderVersions(value){const list=document.querySelector('#career-version-list');list.replaceChildren();
  for(const item of value.versions){const li=document.createElement('li'),text=document.createElement('span');text.textContent=item.confirmed_at.slice(0,10)+' · '+item.experience_count+'段经历'+(item.id===value.profile.current_resume_version_id?' · 当前版本':'');li.append(text,button('查看这一版','data-view-version',item.id));if(item.id!==value.profile.current_resume_version_id)li.append(button('选择这一版','data-activate-version',item.id));list.append(li);}
  if(!value.versions.length){const li=document.createElement('li');li.textContent='尚无已确认版本。';list.append(li);}document.querySelector('#career-version-total').textContent=String(value.total);
  const archives=document.querySelector('#career-archive-list');archives.replaceChildren();for(const item of value.archived){const li=document.createElement('li'),text=document.createElement('span'),restore=button('恢复这段经历','data-restore-experience',item.id);text.textContent=item.section_label+' · '+item.title+' ';restore.dataset.revision=String(item.revision);li.append(text,restore);archives.append(li);}if(!value.archived.length){const li=document.createElement('li');li.textContent='暂无。';archives.append(li);}document.querySelector('#career-archive-total').textContent=String(value.archive_total);
  root.dataset.page=String(value.page);root.dataset.archivePage=String(value.archive_page);
  pagination(document.querySelector('#career-version-pagination'),value.page,value.page_count,page=>`/career?page=${page}&archive_page=${value.archive_page}#career-versions`);
  pagination(document.querySelector('#career-archive-pagination'),value.archive_page,value.archive_page_count,page=>`/career?page=${value.page}&archive_page=${page}#career-archives`);
}
async function refresh(trusted=null){
  const serial=++readSerial;
  try{const value=await requestJSON(`/api/career?page=${root.dataset.page||1}&archive_page=${root.dataset.archivePage||1}`);if(serial!==readSerial)return;
    root.dataset.revision=String(value.profile.revision);root.dataset.hash=value.experience_hash;metadataReady=true;
    const active=new Set(value.experiences.map(row=>row.id));for(const form of forms())if(form.dataset.id&&!active.has(form.dataset.id)){if(changed(form)){form.querySelector('[data-card-status]').textContent='已存卡片已归档，当前草稿仍保留。';}else form.remove();}
    for(const row of value.experiences){let form=forms().find(item=>item.dataset.id===row.id);if(!form){form=makeCard(row);root.querySelector(`[data-career-section="${row.kind}"] .career-cards`).append(form);continue;}
      const observed=Number(form.dataset.revision);if(changed(form)){if(row.revision!==observed&&!(trusted?.id===row.id&&trusted.revision===row.revision))showComparison(form,row);else{form.dataset.revision=String(row.revision);form._baseline=Object.fromEntries(fields.map(key=>[key,row[key]]));}}
      else{fill(form,row);form.dataset.revision=String(row.revision);form._baseline=values(form);form.querySelector('[data-card-compare]').hidden=true;form.querySelector('[data-card-heading]').textContent=row.title;form.querySelector('[data-card-status]').textContent='已保存；修改后只影响下一版。';}
    }
    document.querySelector('#career-current-label').textContent=value.current?'已确认 '+value.current.confirmed_at.slice(0,10)+' 的版本 · '+value.current.experience_count+' 段经历':(value.experiences.length?'已保存 '+value.experiences.length+' 段经历，可以确认这一版。':'还没有确认版本，先保存一段经历。');
    document.querySelector('#career-dirty-label').textContent=value.has_unconfirmed_changes&&value.current?'经历卡片有更新，确认后才用于新面试。':'确认版本保留原样，日后修改会另存一版。';
    document.querySelector('#career-file-saved').hidden=!value.profile.resume_asset_id;document.querySelector('#career-file-controls').hidden=!!value.profile.resume_asset_id;document.querySelector('#career-file-name').textContent=value.profile.resume_original_name||'';renderVersions(value);return value;
  }catch(error){metadataReady=false;throw error;}
}
async function apply(request,result){
  const form=request.formKey?forms().find(item=>keyFor(item)===request.formKey):null;
  if(form&&serialFor(form)===request.formSerial&&JSON.stringify(values(form))===JSON.stringify(request.formValues)){
    tabLearningStore.remove(request.formKey);if(request.newSlot){fill(form,blank(request.newSlot));form._baseline=values(form);form.closest('[data-new-kind]')?.removeAttribute('open');}mark(form);
  }
  output.textContent=request.kind==='snapshot'?'这一版已确认，后来修改不会改写它。':'已保存；后来输入仍作为草稿保留。';
  try{await refresh(result.experience||null);}catch(error){output.textContent+=' 当前状态读取失败，请重读后继续；草稿保留。';}
  if(request.kind==='snapshot'&&result.version_id)output.append(button('查看刚确认的版本','data-view-version',result.version_id));
}
async function fileHash(file){const bytes=new Uint8Array(await crypto.subtle.digest('SHA-256',await file.arrayBuffer()));return Array.from(bytes,value=>value.toString(16).padStart(2,'0')).join('');}
async function run(request,file=null,recover=false){
  if(busy)return;busy=true;controls();output.textContent='正在保存…';
  try{let result;
    if(request.kind==='upload'){
      if(recover){try{result=await requestJSON(`/api/career/resume-file/requests/${encodeURIComponent(request.key)}`);}catch(error){if(error.status!==404)throw error;}}
      if(!result){if(!file){output.textContent='尚未找到回执。请选择原文件再点恢复，原请求和经历草稿仍保留。';return;}
        if(file.size>20*1024*1024||await fileHash(file)!==request.file.sha256||file.name!==request.file.name){output.textContent='请选择上次的同一份文件；待恢复请求没有改变。';return;}
        result=await requestJSON(request.path,{method:request.method,headers:{'Content-Type':'application/pdf','X-Requested-With':'learning-practice','Idempotency-Key':request.key,'X-File-SHA256':request.file.sha256},body:file});}
    }else result=await requestJSON(request.path,{method:request.method,headers:{'Content-Type':'application/json','X-Requested-With':'learning-practice','Idempotency-Key':request.key},body:JSON.stringify(request.values)});
    clearPending(request.key);await apply(request,result);
  }catch(error){output.textContent=error.message;if(error.definitelyRejected){clearPending(request.key);if(error.status===409)metadataReady=false;output.textContent+=' 草稿保留，请重读并比较。';}else output.textContent+=' 结果尚未确认，请恢复上次请求。';}
  finally{busy=false;controls();}
}
function command(kind,path,data,method='POST',extra={}){
  if(busy||pending()){output.textContent='请先恢复上次请求；当前输入已保留。';controls();return;}
  const request={kind,path,values:data,method,key:crypto.randomUUID(),...extra};tabLearningStore.set(pendingKey,request);return run(request);
}
retry.onclick=()=>{const request=pending();if(request)return run(request,document.querySelector('#career-file')?.files[0]||null,true);};
document.querySelector('#career-refresh').onclick=async()=>{try{await refresh();output.textContent='已重读保存的内容；有冲突的经历可比较后再保存，草稿保留。';}catch(error){output.textContent=error.message;}};
document.querySelector('#career-confirm').onclick=()=>{if(!metadataReady){output.textContent='先重读当前内容与版本，再确认；输入保留。';return;}
  const dirty=forms().find(form=>changed(form)&&(form.dataset.id||Object.entries(values(form)).some(([key,value])=>!['kind','section_label','sort_order'].includes(key)&&String(value).trim())));
  if(dirty){dirty.closest('[data-new-kind]')?.setAttribute('open','');dirty.querySelector('[name="content"]').focus();output.textContent='还有未保存修改，请先保存或明确放弃，再确认这一版。';return;}
  return command('snapshot','/api/career/resumes',{expected_revision:Number(root.dataset.revision),expected_experience_hash:root.dataset.hash});};
root.addEventListener('click',async event=>{const add=event.target.closest('[data-add-kind]');if(add){const section=root.querySelector(`[data-new-kind="${add.dataset.addKind}"]`);section.open=true;section.querySelector('[name="title"]').focus();return;}
  const view=event.target.closest('[data-view-version]');if(view){try{const result=await requestJSON(`/api/career/resumes/${encodeURIComponent(view.dataset.viewVersion)}`),target=document.querySelector('#career-version-output');target.textContent='本人填写 · '+result.confirmed_at.slice(0,10)+'\n\n'+result.text;target.hidden=false;document.querySelector('#career-versions').open=true;}catch(error){output.textContent=error.message;}return;}
  const activate=event.target.closest('[data-activate-version]');if(activate)return command('activate',`/api/career/resumes/${encodeURIComponent(activate.dataset.activateVersion)}/activate`,{expected_revision:Number(root.dataset.revision)});
  const restore=event.target.closest('[data-restore-experience]');if(restore)return command('restore',`/api/career/experiences/${encodeURIComponent(restore.dataset.restoreExperience)}/archive`,{expected_revision:Number(restore.dataset.revision),archived:false});
});
document.querySelector('#career-default').onclick=()=>command('default','/api/career/resume-file/default',{expected_revision:Number(root.dataset.revision)});
document.querySelector('#career-upload').onclick=async()=>{const file=document.querySelector('#career-file').files[0];if(!file){output.textContent='请先选择PDF原件，或直接填写经历。';return;}if(busy||pending()){output.textContent='请先恢复上次请求，当前选择和草稿保留。';return;}if(file.size>20*1024*1024){output.textContent='原件最多20MiB。';return;}
  const hash=await fileHash(file);if(busy||pending()){output.textContent='上次请求尚待确认，请先恢复。';return;}
  const request={kind:'upload',path:`/api/career/resume-file/upload?filename=${encodeURIComponent(file.name)}&expected_revision=${root.dataset.revision}`,method:'POST',values:null,key:crypto.randomUUID(),file:{name:file.name,sha256:hash}};tabLearningStore.set(pendingKey,request);return run(request,file);
};
for(const form of forms())bindForm(form);controls();if(pending())output.textContent='上次保存结果尚未确认，可恢复原请求；当前经历草稿保留。';
})();
