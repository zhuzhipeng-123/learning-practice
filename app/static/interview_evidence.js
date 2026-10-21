window.createInterviewEvidence = (root, {prepareReview=null, generateReference=null}={}) => {
const sessionId = root.dataset.sessionId;
const mainQuestion = document.querySelector('[data-main-question]');
const mainQuestionFallback = mainQuestion.textContent;
const loadMainMaterials = () => requestJSON(`/api/questions/${root.dataset.questionId}/versions/${root.dataset.questionVersion}/prompt-materials`)
  .then(data => learningMaterials.render(mainQuestion, data.materials,
    blockId => `/api/questions/${root.dataset.questionId}/versions/${root.dataset.questionVersion}/materials/${encodeURIComponent(blockId)}`,
    mainQuestionFallback))
  .catch(() => learningMaterials.showLoadFailure(mainQuestion, loadMainMaterials));
loadMainMaterials();
let referenceRevision = 0;
const referencePanel = document.querySelector('#interview-reference-panel');
function hideReference() { referenceRevision += 1; referencePanel.hidden = true; }
document.querySelector('#hide-interview-reference').onclick = hideReference;
async function showReference(turnId, generate=false) {
  const revision = ++referenceRevision;
  const status = document.querySelector('#interview-reference-status');
  const content = document.querySelector('#interview-reference-content');
  document.querySelector('.interview-toolbox').open = true;
  referencePanel.hidden = false; content.replaceChildren();
  status.textContent = generate ? '正在为原问题补充并核对答案…' : '正在读取这道题的参考答案…';
  try {
    const path = `/api/interviews/${sessionId}/reference${generate ? '/generate' : ''}`;
    const body = {turn_id:turnId || null};
    const data = generate ? await generateReference(turnId, path, body)
      : await requestJSON(path, {method:'POST', headers:{'Content-Type':'application/json','X-Requested-With':'learning-practice'}, body:JSON.stringify(body)});
    if (revision !== referenceRevision) return;
    if (!data.available) {
      status.textContent = data.message;
      if (data.can_generate && generateReference) {
        const button = document.createElement('button'); button.textContent = '为这道旧题补充参考答案';
        button.onclick = () => showReference(turnId, true); content.append(button);
      } else {
        if (data.source_url) appendReferenceSource(content, data.source_url);
        const sources = document.createElement('a'); sources.href = '/sources';
        sources.textContent = '检查题库与来源'; content.append(sources);
      }
      return;
    }
    status.textContent = data.message || (data.model_generated ? '模型参考答案，已记录答案暴露；关键结论仍需核对。' : '来源参考答案，已记录答案暴露。');
    const title = document.createElement('h4'), answer = document.createElement('div');
    title.textContent = data.question;
    const rendered = learningMaterials.render(answer, data.materials,
      blockId => `/api/questions/${data.question_id}/versions/${data.question_version_id}/materials/${encodeURIComponent(blockId)}`,
      data.reference_text);
    if (!rendered) renderModelText(answer, data.reference_text);
    content.append(title, answer);
    for (const message of data.gaps || []) {
      const gap = document.createElement('p'); gap.className = 'notice material-gap';
      gap.textContent = message; content.append(gap);
    }
    if (data.reference_state === 'incomplete') {
      const retry = document.createElement('button'); retry.textContent = '重新读取这道题的参考素材';
      retry.onclick = () => showReference(turnId); content.append(retry);
      if (data.source_url) appendReferenceSource(content, data.source_url);
      const sources = document.createElement('a'); sources.href = '/sources';
      sources.textContent = '检查题库与来源'; content.append(sources);
    }
    if (data.reference_correction) {
      const correction = document.createElement('p'); correction.textContent = '本版本参考校正：' + data.reference_correction.content;
      content.append(correction);
      for (const url of data.reference_correction.sources) {
        appendReferenceSource(content, url);
      }
    }
  } catch (error) {
    if (revision !== referenceRevision) return;
    status.textContent = error.message;
    const retry = document.createElement('button'); retry.textContent = '重试读取或补充答案';
    retry.onclick = () => showReference(turnId, generate); content.append(retry);
  }
}
root.addEventListener('click', event => {
  const button = event.target.closest('[data-reference-turn]');
  if (button) showReference(button.dataset.referenceTurn);
});
function showDialogue(data) {
  document.querySelector('#saved-dialogue').replaceChildren(...data.turns.map(turn => {
    const section = document.createElement('section'), title = document.createElement('h4');
    section.className = `interview-turn interview-turn-${turn.role}`; section.dataset.turnId = turn.id;
    const content = document.createElement('div'); content.className = 'prose';
    title.textContent = turn.role === 'user' ? '我' : turn.is_feedback ? '面试总结' : '面试官';
    if (turn.role === 'user') content.textContent = turn.content;
    else renderModelText(content, turn.content);
    section.append(title, content);
    if (turn.role === 'assistant' && !turn.is_feedback) {
      const tools = document.createElement('details'), summary = document.createElement('summary');
      summary.textContent = '这次问题的参考与复习'; tools.append(summary);
      const review = document.createElement('button'); review.textContent = '这次追问不会，整理成复习题';
      review.dataset.reviewTurn = turn.id; review.onclick = () => prepareReview(turn, review);
      const reference = document.createElement('button'); reference.textContent = '查看这次追问的参考答案';
      reference.dataset.referenceTurn = turn.id; tools.append(reference); if (prepareReview) tools.append(review); section.append(tools);
    }
    return section;
  }));
  document.querySelector('#interview-turn-count').textContent = data.turns.length;
}
return {hideReference, showReference, showDialogue};
};
