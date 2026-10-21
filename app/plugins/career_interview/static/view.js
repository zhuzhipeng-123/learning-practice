(() => {
function node(tag,text){const item=document.createElement(tag);if(text!==undefined)item.textContent=text;return item;}
function article(target,title,body){const block=node('article'),text=node('pre',body);text.className='ci-text';block.append(node('h4',title),text);target.append(block);return block;}
function claimText(item){const experience=item.experience;return [
  item.source_type==='experience'?'来源：本人确认的整段经历':item.origin==='manual_addendum'?'来源：本人补充的主张':'来源：本人确认经历的连续原话',
  experience?[experience.section_label,experience.organization,experience.role,experience.period].filter(Boolean).join(' · '):'',
  item.claim_text,item.source_span?'引用原话：'+item.source_span.quote:'',
  item.contribution?'本人贡献：'+item.contribution:'',item.metric_definition?'指标口径：'+item.metric_definition:'',
  '材料状态：'+({needs_evidence:'待补证据',material_provided:'已有材料',user_confirmed:'本人已核对'}[item.evidence_state]||'待核对'),
  item.missing_items?'待补项：'+item.missing_items:'',
  '确认版本保留原文；材料存在不等于经历已证实。'].filter(Boolean).join('\n\n');}
function evidenceText(item){return [item.excerpt,'材料类型：'+({implementation:'实现',experiment:'实验',test:'测试',document:'文档',demo:'演示',explanation:'说明'}[item.kind]||item.kind),
  item.locator?'定位：'+item.locator:'',item.url?'来源链接：'+item.url:'',item.commit_hash?'提交：'+item.commit_hash:'','范围与局限：'+(item.limitations||'未填写')].filter(Boolean).join('\n\n');}
function renderMaterials(target,context,remove){target.replaceChildren();target.append(node('p','本轮仅使用以下选择的文字。来源：本人填写。'));
  function cancel(block,kind,id){if(!remove)return;const button=node('button','本次不使用这一项');button.type='button';button.onclick=()=>remove(kind,id);block.append(button);}
  for(const row of context.materials.claims)cancel(article(target,row.title,claimText(row)),row.source_type==='experience'?'experience_ids':'claim_ids',row.id);
  for(const row of context.materials.evidence)cancel(article(target,row.title,evidenceText(row)),'evidence_ids',row.id);
  if(context.materials.jd){const row=context.materials.jd;cancel(article(target,'岗位：'+row.title,[row.organization,row.source_url,row.body_text].filter(Boolean).join('\n\n')),'jd_version_id',row.id);}
  if(context.direction)article(target,'本轮关注点',context.direction);
}
window.careerInterviewView={node,article,renderMaterials};
})();
