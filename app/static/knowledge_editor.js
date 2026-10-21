(() => {
const root = document.querySelector('#knowledge-editor'), questionId = root.dataset.questionId;
const status = document.querySelector('#knowledge-status');
const requestedVersion = new URLSearchParams(location.search).get('version');
const versionSelect = document.querySelector('#knowledge-version');
if (requestedVersion && [...versionSelect.options].some(option => option.value === requestedVersion)) {
  versionSelect.value = requestedVersion;
}
const prompt = document.querySelector('#knowledge-prompt'), reference = document.querySelector('#knowledge-reference');
const category = document.querySelector('#knowledge-category'), verified = document.querySelector('#knowledge-verified');
const correction = document.querySelector('#correction-content'), sources = document.querySelector('#correction-sources');
let current = null;
const correctionDraftKey = versionId => `learning-knowledge-correction-draft-${questionId}-${versionId}`;
function rememberCorrectionDraft() {
  if (current) tabLearningStore.set(correctionDraftKey(current.version_id),
    {content:correction.value, sources:sources.value});
}
correction.addEventListener('input', rememberCorrectionDraft);
sources.addEventListener('input', rememberCorrectionDraft);
function showPendingRecovery() {
  for (const kind of ['content', 'correction']) {
    const pending = learningStore.get(`learning-knowledge-${questionId}-${kind}`);
    if (!pending) continue;
    if (!status.textContent) status.textContent = '上次保存结果未确认，请恢复原请求后再继续编辑。';
    const retry = document.createElement('button');
    retry.className = 'knowledge-recovery';
    retry.textContent = kind === 'correction' ? '恢复上次参考校正' : '恢复上次版本保存';
    retry.onclick = async () => {
      if (!current) {
        const versionId = kind === 'correction' && pending.path.match(/^\/api\/versions\/([^/]+)\/correction$/)?.[1];
        if (versionId && [...versionSelect.options].some(option => option.value === versionId)) versionSelect.value = versionId;
        await load();
      }
      if (current) await save(kind, pending);
    };
    status.append(retry);
  }
}
for (const field of [prompt, reference]) field.addEventListener('input', () => { verified.checked = false; });
function renderMaterials(target, label, values, role) {
  target.replaceChildren();
  const heading = document.createElement('h4'); heading.textContent = label;
  const content = document.createElement('div'); target.append(heading, content);
  const shown = learningMaterials.render(content, values,
    blockId => `/api/questions/${questionId}/versions/${current.version_id}/materials/${encodeURIComponent(blockId)}`,
    '');
  target.hidden = !shown;
  if (shown && role === 'reference') {
    const note = document.createElement('p'); note.className = 'muted';
    note.textContent = '这里显示所选版本的答案图片与表格；本次查看已记录答案暴露。';
    heading.after(note);
  }
}
async function load() {
  const unlock = lockControls(root.querySelectorAll('button,input,textarea,select'));
  try {
    current = await requestJSON(`/api/questions/${questionId}/knowledge`, {method:'POST',
      headers:{'Content-Type':'application/json','X-Requested-With':'learning-practice'},
      body:JSON.stringify({version_id:document.querySelector('#knowledge-version').value})});
    prompt.value = current.prompt; reference.value = current.reference_text; category.value = current.category_path;
    const sourceContext=document.querySelector('#knowledge-source-context');
    if(sourceContext && current.source_context){
      sourceContext.replaceChildren();
      for(const [label,value] of [['所选版本的一级标题',current.source_context.h1],['所选版本的二级标题',current.source_context.h2]]){
        const p=document.createElement('p');p.textContent=label+'：'+(value||'旧快照缺少可确认的标题');sourceContext.append(p);
      }
      if(current.source_context.url){const a=document.createElement('a');a.href=current.source_context.url;a.textContent='回到原文对应题目';a.target='_blank';a.rel='noopener noreferrer';sourceContext.append(a);}
    }
    [prompt, reference, category].forEach(field => { field.readOnly = !current.editable; });
    verified.checked = current.reference_verification.verified;
    correction.value = current.reference_correction?.content || '';
    sources.value = (current.reference_correction?.sources || []).join('\n');
    const draft = tabLearningStore.get(correctionDraftKey(current.version_id));
    if (draft && typeof draft.content === 'string' && typeof draft.sources === 'string') {
      correction.value = draft.content; sources.value = draft.sources;
    }
    renderMaterials(document.querySelector('#knowledge-prompt-materials'), '冻结题干中的图片与表格', current.prompt_materials, 'prompt');
    renderMaterials(document.querySelector('#knowledge-reference-materials'), '冻结参考中的图片与表格', current.reference_materials, 'reference');
    document.querySelector('#knowledge-fields').hidden = false;
    document.querySelector('#knowledge-derived').hidden = !current.editable;
    status.textContent = '已读取保存内容。修改题干或答案后，需要重新核对才能勾选核验。';
  } catch (error) { status.textContent = error.message; }
  finally { unlock(); showPendingRecovery(); }
}
document.querySelector('#load-knowledge').onclick = load;
async function save(kind, pending) {
  if (!current) return;
  const isCorrection = kind === 'correction';
  const body = pending?.values || (isCorrection ? {content:correction.value,
    sources:sources.value.split('\n').map(line => line.trim()).filter(Boolean), expected_id:current.reference_correction?.id || ''}
    : {expected_version_id:current.version_id, prompt:prompt.value, reference_text:reference.value,
       category_path:category.value, reference_verified:verified.checked});
  const path = pending?.path || (isCorrection ? `/api/versions/${current.version_id}/correction` : `/api/questions/${questionId}/knowledge`);
  const unlock = lockControls(root.querySelectorAll('button,input,textarea,select'));
  const key = `learning-knowledge-${questionId}-${kind}`;
  try {
    const data = await savedRequest(key, path, body, 'PUT');
    if (isCorrection) {
      const targetVersion = path.match(/^\/api\/versions\/([^/]+)\/correction$/)?.[1];
      if (targetVersion === current.version_id) {
        current.reference_correction = data;
        const currentSources = sources.value.split('\n').map(line => line.trim()).filter(Boolean);
        if (correction.value === body.content && JSON.stringify(currentSources) === JSON.stringify(body.sources)) {
          tabLearningStore.remove(correctionDraftKey(targetVersion));
        }
      }
    }
    else {
      if (data.current_version_id && data.current_version_id !== data.version_id) {
        const select = document.querySelector('#knowledge-version');
        if (![...select.options].some(option => option.value === data.current_version_id)) select.add(new Option('最新保存版本', data.current_version_id));
        select.value = data.current_version_id;
        status.textContent = '上次保存已恢复，题库已有更新版本。请重新读取后继续编辑；当前草稿保留。';
        return;
      }
      const changedVersion = current.version_id !== data.version_id;
      current.version_id = data.version_id;
      root.dataset.currentVersion = data.version_id;
      const select = document.querySelector('#knowledge-version');
      if (![...select.options].some(option => option.value === data.version_id)) select.add(new Option('刚保存的新版本', data.version_id));
      select.value = data.version_id;
      if (changedVersion) { current.reference_correction = null; correction.value = ''; sources.value = ''; }
      document.querySelector('#question-heading').textContent = body.prompt;
      document.querySelector('#question-metadata').textContent = body.category_path + ' · 派生题';
      document.querySelector('#knowledge-verification-status').textContent = body.reference_verified ? '当前参考已由你核对' : '当前参考待核对，不能用于自动评分；你仍可手动评价。';
    }
    status.textContent = isCorrection ?
      (correction.value === body.content ? '校正已保存；新评价会使用它，历史请求保持原依据。' : '上次校正已恢复；当前输入仍是草稿，请另行保存。') :
      '新版本已保存。已安排的任务和旧作答仍使用原版本。';
    showPendingRecovery();
  } catch (error) {
    status.textContent = error.message;
    if (error.pending) showPendingRecovery();
  } finally { unlock(); }
}
document.querySelector('#save-knowledge').onclick = () => save('content');
document.querySelector('#save-correction').onclick = () => save('correction');
showPendingRecovery();
})();
