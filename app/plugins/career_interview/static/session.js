(() => {
const root=document.querySelector('#career-interview-session');if(!root)return;
const identifier=root.dataset.session,base='/api/career/interviews/'+encodeURIComponent(identifier);
const status=document.querySelector('#ci-status'),retry=document.querySelector('#ci-retry'),input=document.querySelector('#ci-answer'),form=document.querySelector('#ci-answer-form');
const output=document.querySelector('#ci-reveal-output'),pages=document.querySelector('#ci-dialogue-pages');
const pendingKey='learning-career-interview-request-'+identifier,draftKey='learning-career-interview-draft-'+identifier;
let state=JSON.parse(document.querySelector('#ci-initial').textContent),busy=false,ready=true,readSequence=0;
let serial=Number(tabLearningStore.get(draftKey+'-serial')||0);const {node,article,renderMaterials}=careerInterviewView;
const pending=()=>tabLearningStore.get(pendingKey),draft=()=>tabLearningStore.get(draftKey);
if(typeof draft()?.content==='string')input.value=draft().content;
function remember(){serial++;tabLearningStore.set(draftKey+'-serial',serial);tabLearningStore.set(draftKey,{replyTo:draft()?.replyTo||state.current_question?.id||null,content:input.value});form.dataset.dirty='true';controls();}
function draftConflict(){return !!(draft()&&state.current_question&&draft().replyTo!==state.current_question.id);}
input.addEventListener('input',remember);form.dataset.dirty=String(!!draft());
function controls(){retry.hidden=!pending();retry.disabled=busy;document.querySelector('#ci-answer-save').disabled=busy||!!pending()||!ready||state.status!=='active'||!state.current_question||draftConflict();
 document.querySelector('#ci-answer-continue').disabled=document.querySelector('#ci-answer-save').disabled;
 document.querySelector('#ci-followup').disabled=busy||!!pending()||!ready||state.status!=='active';
 document.querySelector('#ci-feedback').disabled=busy||!!pending()||!ready||state.revision<2||state.status==='preparing';
 for(const button of document.querySelector('#ci-feedback-list').children)button.disabled=busy||!!pending()||!ready;
 for(const button of document.querySelector('#ci-feedback-pages').children)if(button.tagName==='BUTTON')button.disabled=busy||!!pending()||!ready;
 document.querySelector('#ci-draft-rebase').hidden=!draftConflict();document.querySelector('#ci-draft-rebase').disabled=busy||!!pending()||!ready;
 document.querySelector('#ci-opening').disabled=busy||!!pending()||!ready;document.querySelector('#ci-end').disabled=busy||!!pending()||!ready;
 for(const button of root.querySelectorAll('[data-ci-reveal]'))button.disabled=busy||!!pending()||!ready;}
function paint(){document.querySelector('#ci-session-label').textContent=({preparing:'等待首问',active:'进行中',ended:'已结束'})[state.status]+' · 第'+state.revision+'次更新';
 document.querySelector('#ci-question-panel').hidden=!state.current_question;document.querySelector('#ci-question').textContent=state.current_question?.content||'';
 document.querySelector('#ci-opening').hidden=state.status!=='preparing';document.querySelector('#ci-opening').textContent=state.opening_job.status==='failed'?'重试原首问':'生成已冻结资料的首问';
 document.querySelector('#ci-job-status').textContent=state.status==='preparing'?(state.opening_job.error||'首问尚未完成，可显式恢复原请求。'):'';
 document.querySelector('#ci-saved-label').hidden=!state.awaiting_followup;document.querySelector('#ci-end').hidden=state.status==='ended';
 document.querySelector('#ci-followup').hidden=!state.awaiting_followup||state.status!=='active';
 const list=document.querySelector('#ci-feedback-list');list.replaceChildren();
 for(const item of state.feedbacks||[]){const button=node('button','查看截至第'+item.conversation_revision+'次更新的反馈'+(item.conversation_revision<state.revision?'（较早记录）':''));button.type='button';button.disabled=busy||!!pending()||!ready;button.onclick=()=>command('reveal',base+'/reveal',{expected_revision:state.revision,kind:'feedback',page:1,feedback_id:item.id});list.append(button);}
 const navigation=document.querySelector('#ci-feedback-pages');navigation.replaceChildren();if(state.feedback_total){navigation.append(node('span','反馈第'+state.feedback_page+' / '+state.feedback_page_count+'页 · 共'+state.feedback_total+'份'));for(const [label,page] of [['较新反馈',state.feedback_page-1],['较早反馈',state.feedback_page+1]])if(page>=1&&page<=state.feedback_page_count){const button=node('button',label);button.type='button';button.onclick=()=>readFeedbackPage(page);navigation.append(button);}}
 controls();}
async function refresh(feedbackPage=state.feedback_page||1){const sequence=++readSequence;try{const value=await requestJSON(base+'/status?feedback_page='+feedbackPage);if(sequence!==readSequence)return false;state=value;ready=true;paint();return true;}catch(error){if(sequence===readSequence){ready=false;controls();}throw error;}}
async function readFeedbackPage(page){if(busy||pending())return;try{await refresh(page);status.textContent='已读取反馈目录，正文仍需点击查看。';}catch(error){status.textContent=error.message;}}
function renderReveal(request,value){output.hidden=false;pages.replaceChildren();if(request.payload.kind==='materials')renderMaterials(output,value.context);else{output.replaceChildren();if(request.payload.kind==='feedback'){
 const feedback=value.feedback;output.append(node('p',value.notice),node('p','反馈截至第'+feedback.conversation_revision+'次对话更新。'));
 if(Number.isInteger(value.exposed_question_count))output.append(node('p','本次按已确认关联记录了'+value.exposed_question_count+'道题的曝光；阅读范围与时间已冻结。'));
 const window=feedback.context_window;output.append(node('p','包含第'+window.included_first_ordinal+'至'+window.included_last_ordinal+'条；省略更早'+window.omitted_turns+'条。'+(window.unanswered_assistant_ids.length?'最后一问尚未回答。':'')));
 const labels={strength:'表现',mistake:'知识错误判断',gap:'待补知识',evidence_gap:'材料缺口',correction:'自我修正'};
 for(const [index,item] of feedback.payload.observations.entries()){const block=article(output,labels[item.kind]+' · 你的第'+feedback.turn_ordinals[item.turn_id]+'条原话',item.comment);block.append(node('blockquote',item.quote));if(item.kind==='correction')block.append(node('p','更早第'+feedback.turn_ordinals[item.prior_turn_id]+'条原话：'),node('blockquote',item.prior_quote));if(root.dataset.knowledgeLinks==='true'){const link=node('a','把这条观察关联到 Wiki');link.href='/career/knowledge-links?'+new URLSearchParams({session_id:identifier,feedback_id:feedback.id,observation_index:index});block.append(link);}}
 for(const gap of feedback.payload.knowledge_gaps)article(output,'建议核对的知识点 · 观察'+(gap.observation_index+1),gap.summary);
 for(const step of feedback.payload.next_steps)article(output,'下一步',step);
 }else if(request.payload.kind==='dialogue'){
 for(const row of value.turns)article(output,row.role==='user'?'你的原话 · 第'+row.ordinal+'条':'面试官 · 第'+row.ordinal+'条',row.content);
 function pageButton(label,page){const button=node('button',label);button.type='button';button.onclick=()=>reveal('dialogue',page);pages.append(button);}
 if(value.page>1)pageButton('上一页',value.page-1);pages.append(node('p','第'+value.page+' / '+value.page_count+'页 · 共'+value.total+'条'));if(value.page<value.page_count)pageButton('下一页',value.page+1);
 }else{output.append(node('p',value.notice));for(const row of value.questions){const block=article(output,row.question.question,'');for(const check of row.question.checkpoints){const text=node('p',(check.basis==='to_confirm'?'待核查：':'材料依据：')+check.text);block.append(text);for(const ref of check.source_refs)block.append(node('blockquote',ref.quote));}}}}
 output.prepend(node('p','截至第'+value.revision+'次更新的冻结记录。'));}
async function apply(request,value){if(request.kind==='answer'){
  if(serial===request.serial&&input.value===request.draft){tabLearningStore.remove(draftKey);input.value='';form.dataset.dirty='false';}
  status.textContent='回答已保存。'+(draft()?'当前新草稿保留。':'');
  if(request.followupKey){state={...state,revision:value.revision,current_question:null,awaiting_followup:true};const next={kind:'followup',path:base+'/followup',payload:{expected_revision:value.revision,conversation_revision:null},key:request.followupKey};tabLearningStore.set(pendingKey,next);paint();return next;}
 }else if(request.kind==='followup')status.textContent='回答与追问均已保存。'+(draft()?'新草稿保留，请核对当前问题。':'');
 else if(request.kind==='feedback'){state.feedback_page=1;status.textContent='反馈已保存，点击对应记录后逐条核对。';}
 else if(request.kind==='end')status.textContent='面试已结束，记录保留。';else{renderReveal(request,value);status.textContent='已读取这次明确选择的记录。';}
 try{await refresh();}catch(error){status.textContent+=' 当前状态读取失败，请重读后继续；原文保留。';}}
async function run(request){if(busy)return;let next=null;busy=true;controls();status.textContent=request.kind==='answer'?'正在保存回答…':request.kind==='followup'?'回答已保存，正在请求追问…':'正在处理…';try{
 const value=await requestJSON(request.path,{method:'POST',headers:{'Content-Type':'application/json','X-Requested-With':'learning-practice','Idempotency-Key':request.key},body:JSON.stringify(request.payload)});
 readSequence++;if(pending()?.key===request.key)tabLearningStore.remove(pendingKey);next=await apply(request,value);
}catch(error){status.textContent=(request.kind==='followup'?'回答已保存，追问尚未完成。':'')+error.message;if(error.definitelyRejected){if(pending()?.key===request.key)tabLearningStore.remove(pendingKey);if(error.status===409)ready=false;status.textContent+=' 草稿保留，请重读当前轮次后再决定。';}else status.textContent+=' 结果尚未确认，请恢复原请求；新草稿保留。';}finally{busy=false;controls();}if(next)return run(next);}
function command(kind,path,payload,extra={}){if(busy||pending()||!ready){status.textContent='先恢复原请求或重读当前轮次；草稿保留。';return;}const request={kind,path,payload,key:crypto.randomUUID(),...extra};tabLearningStore.set(pendingKey,request);return run(request);}
function saveAnswer(continued){if(!state.current_question||state.status!=='active'||draftConflict())return;if(!input.value.trim()){status.textContent='先写下你的回答。';return;}return command('answer',base+'/answers',{expected_revision:state.revision,reply_to_turn_id:state.current_question.id,content:input.value},{serial,draft:input.value,...(continued?{followupKey:crypto.randomUUID()}:{})});}
form.onsubmit=event=>{event.preventDefault();return saveAnswer(false);};
document.querySelector('#ci-answer-continue').onclick=()=>saveAnswer(true);
document.querySelector('#ci-followup').onclick=()=>command('followup',base+'/followup',{expected_revision:state.revision,conversation_revision:null});
document.querySelector('#ci-feedback').onclick=()=>{const input=document.querySelector('#ci-feedback-revision'),revision=input.value===''?null:Number(input.value);if(revision!==null&&(!Number.isInteger(revision)||revision<2||revision>state.revision-(state.status==='ended'?1:0))){status.textContent='请选择已有回答的对话范围。';return;}return command('feedback',base+'/feedback',{expected_revision:state.revision,conversation_revision:revision});};
retry.onclick=()=>{if(pending())return run(pending());};
document.querySelector('#ci-refresh').onclick=async()=>{try{await refresh();status.textContent='已重读当前轮次；未提交草稿保留，请核对当前问题后继续。';}catch(error){status.textContent=error.message+' 草稿保留，请稍后重读。';}};
document.querySelector('#ci-opening').onclick=async()=>{if(busy||pending()||!ready)return;busy=true;controls();status.textContent='正在请求原首问…';try{await requestJSON(base+'/opening',{method:'POST',headers:{'X-Requested-With':'learning-practice'}});await refresh();status.textContent='首问已保存。';}catch(error){status.textContent='首问尚未确认：'+error.message+' 可重读状态或显式恢复原首问。';try{await refresh();}catch{/* A failed read keeps controls blocked until an explicit refresh. */}}finally{busy=false;controls();}};
document.querySelector('#ci-end').onclick=()=>command('end',base+'/end',{expected_revision:state.revision});
document.querySelector('#ci-draft-rebase').onclick=()=>{if(busy||pending()||!ready||!state.current_question)return;serial++;tabLearningStore.set(draftKey+'-serial',serial);tabLearningStore.set(draftKey,{replyTo:state.current_question.id,content:input.value});status.textContent='已明确保留草稿用于当前问题，请核对后保存。';controls();};
document.querySelector('#ci-draft-discard').onclick=()=>{if(busy||pending()){status.textContent='先恢复原请求，再决定是否放弃新草稿。';return;}input.value='';serial++;tabLearningStore.set(draftKey+'-serial',serial);tabLearningStore.remove(draftKey);form.dataset.dirty='false';status.textContent='已放弃本页未提交草稿，已存回答保持原样。';controls();};
function reveal(kind,page=1){return command('reveal',base+'/reveal',{expected_revision:state.revision,kind,page});}
for(const button of root.querySelectorAll('[data-ci-reveal]'))button.onclick=()=>reveal(button.dataset.ciReveal);
if(pending())status.textContent='上次请求结果未确认，请恢复原请求；当前草稿保留。';else if(draft())status.textContent='已恢复本页未提交草稿，请核对当前问题再保存。';paint();
})();
