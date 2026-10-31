const generate = document.querySelector('#create-plan');
const feedback = document.querySelector('#plan-result');
const oldPercent = document.querySelector('#old-percent');
const adoptLegacy = document.querySelector('#adopt-legacy');
const scopeInputs = [...document.querySelectorAll('.module-scope')];
const savedScope = JSON.parse(document.querySelector('#saved-theory-scope').textContent);
function hideSettledPlanFeedback() {
  if (!feedback.querySelector('button')) feedback.hidden = true;
}
function applyScope(ids) {
  const selected = new Set(ids);
  scopeInputs.forEach(input => { input.checked = selected.has(input.dataset.moduleId); });
}
applyScope(savedScope);
function scopes() {
  return scopeInputs.filter(input => input.checked).map(input => input.dataset.moduleId);
}
function updateSummary() {
  const selected = scopes().length;
  const summary = selected ? `已选择 ${selected} / ${scopeInputs.length} 份文档，只从这些文档抽题。` : '尚未选择八股文档。';
  document.querySelector('#quota-summary').textContent = summary;
  document.querySelector('#document-scope-count').textContent = `${selected} / ${scopeInputs.length} 份`;
}
scopeInputs.forEach(input => input.addEventListener('change', () => {
  updateSummary(); showSavedTasks(); hideSettledPlanFeedback();
}));
document.querySelector('#select-all-documents')?.addEventListener('click', () => {
  scopeInputs.forEach(input => { input.checked = true; });
  updateSummary(); showSavedTasks(); hideSettledPlanFeedback();
});
updateSummary();
const choices = [...scopeInputs, document.querySelector('#code-target'), document.querySelector('#theory-target'), oldPercent].filter(Boolean);
function updateRatioPreview() {
  const preview = document.querySelector('#old-percent-preview');
  if (!preview) return;
  const total = Number(document.querySelector('#code-target').value) + Number(document.querySelector('#theory-target').value);
  const percent = Number(oldPercent.value);
  const old = Math.floor((total * percent + 50) / 100);
  preview.textContent = oldPercent.checkValidity() ? `本批 ${total} 题，预计新题 ${total-old} / 复习题 ${old}（复习题 ${percent}%）。` : '请输入0–100的整数。';
  const workload = document.querySelector('#pending-workload');
  const pending = Number(generate.dataset.pendingCount || 0);
  if (workload) workload.textContent = `已有 ${pending} 题待练，本次新增 ${total} 题，确认后预计共待练 ${pending + total} 题。候选不足时按实际数量安排。`;
}
updateRatioPreview();
const selectionState = () => JSON.stringify(choices.map(input => input.type === 'checkbox' ? input.checked : input.value));
let originalSelection = selectionState();
let ready = Boolean(generate.dataset.batchKey);
let viewRevision = 0;
function showSavedTasks() {
  const changed = selectionState() !== originalSelection;
  document.querySelector('#unapplied-selection').hidden = ready && !changed;
  document.querySelector('#unapplied-selection').textContent = changed
    ? '选择已修改，当前题单或旧题单仍保留；确认后才会更新。'
    : adoptLegacy ? '旧题单尚未确认。请明确采用，或重新安排今天的题单。'
    : '选择题量并点击“确认今日题单”，题目才会出现在这里。';
  document.querySelector('#daily-task-list').hidden = !ready;
  document.querySelector('#saved-task-count').hidden = !ready;
}
choices.forEach(input => input.addEventListener('input', () => {
  showSavedTasks();
  updateRatioPreview();
  hideSettledPlanFeedback();
}));
function selectionFor(codeTarget, theoryTarget, selectedScope, percent=40) {
  const selected = new Set(selectedScope);
  return JSON.stringify(choices.map(input => input.type === 'checkbox'
    ? selected.has(input.dataset.moduleId)
    : String(input.id === 'old-percent' ? percent : input.id === 'code-target' ? codeTarget : theoryTarget)));
}
async function applyPlan(data, body) {
  const revision = ++viewRevision;
  const sentSelection = body
    ? selectionFor(body.code_target, body.theory_target, body.theory_scope ?? savedScope, body.old_percent ?? 40)
    : originalSelection;
  const preserveSelection = selectionState() !== sentSelection;
  const html = await requestText('/', {cache:'no-store'});
  if (revision !== viewRevision) return;
  const documentCopy = new DOMParser().parseFromString(html, 'text/html');
  const savedButton = documentCopy.querySelector('#create-plan');
  if (data && savedButton.dataset.batchKey !== data.batch_key) {
    const error = Error('题单已在其他页面更新，请读取最新题单后再决定。');
    error.staleBatch = true;
    throw error;
  }
  const regions = ['daily-practice','plan-progress','practice-queue'].map(id => [id,documentCopy.getElementById(id)]);
  const savedCode = documentCopy.getElementById('code-target');
  const savedTheory = documentCopy.getElementById('theory-target');
  const scopeText = documentCopy.querySelector('#saved-theory-scope')?.textContent;
  if (regions.some(([,region]) => !region) || !savedCode || !savedTheory || !scopeText)
    throw Error('题量已保存，请重新读取题单。');
  const selectedScope = JSON.parse(scopeText);
  regions.forEach(([id,region]) => document.getElementById(id).replaceWith(region));
  window.learningPreviousNotes?.bind();
  if (!preserveSelection) {
    document.querySelector('#code-target').value = savedCode.value;
    document.querySelector('#theory-target').value = savedTheory.value;
    if (oldPercent) oldPercent.value = documentCopy.getElementById('old-percent')?.value ?? String(data?.old_percent ?? 40);
    applyScope(selectedScope);
    updateRatioPreview();
    updateSummary();
  }
  originalSelection = selectionFor(savedCode.value, savedTheory.value, selectedScope, documentCopy.getElementById('old-percent')?.value ?? data?.old_percent ?? 40);
  generate.dataset.planId = savedButton.dataset.planId || data?.plan_id || '';
  generate.dataset.batchKey = savedButton.dataset.batchKey;
  generate.dataset.pendingCount = savedButton.dataset.pendingCount || '0';
  ready = Boolean(generate.dataset.batchKey);
  generate.textContent = ready || Number(generate.dataset.pendingCount) ? '确认并新增题单' : '确认今日题单';
  showSavedTasks(); updateRatioPreview();
  if (body) {
    const shortages = Object.entries(data.shortages || {}).map(([kind,n])=>`${kind==='code'?'代码':kind==='unallocated'?'八股总计':kind}缺 ${n} 题`).join('；');
    feedback.textContent = (shortages ? `新题单已保存。${shortages}。` : '新题单已保存，此前未完成练习仍保留。')
      + (preserveSelection ? ' 当前新选择尚未应用。' : '');
  }
}
async function savePlan(body, path, method) {
  const unlock = lockControls([generate, adoptLegacy, ...choices].filter(Boolean));
  const keyName = `learning-plan-${body.plan_date}`;
  feedback.hidden = false;
  feedback.textContent = '正在从本地题库抽取…';
  try {
    const data = await savedRequest(keyName, path, body, method);
    try { await applyPlan(data, body); }
    catch (error) {
      feedback.textContent = error.message;
      const retry = document.createElement('button');
      retry.textContent = error.staleBatch ? '读取最新题单' : '重新读取已保存的题单';
      retry.onclick = async () => {
        try { if (error.staleBatch) await refreshToday(); else await applyPlan(data, body); }
        catch (failure) { feedback.textContent = failure.message; }
      };
      feedback.append(retry);
    }
  } catch(error) {
    feedback.textContent = error.message;
    if (error.pending) {
      const retry = document.createElement('button'); retry.textContent = '恢复上次保存';
      retry.onclick = () => savePlan(error.pending.values, error.pending.path, error.pending.method || 'POST');
      feedback.append(retry);
    }
  } finally { unlock(); }
}
generate.addEventListener('click', () => {
  try {
    const code = document.querySelector('#code-target'), theory = document.querySelector('#theory-target');
    if (!code.checkValidity() || !theory.checkValidity() || (oldPercent && !oldPercent.checkValidity())) throw Error('题量和旧题比例必须是0–100的整数。');
    const body = {plan_date:generate.dataset.date,code_target:Number(code.value),theory_target:Number(theory.value),module_quotas:{},theory_scope:scopes(),theory_catalog_version:generate.dataset.catalogVersion,fresh_batch:true,old_percent:Number(oldPercent?.value ?? 40),expected_batch:generate.dataset.batchKey || ''};
    if (body.theory_target > 0 && !body.theory_scope.length) throw Error('八股题量大于 0 时至少选择一份文档。');
    const path = generate.dataset.planId ? `/api/plans/${generate.dataset.planId}` : '/api/plans';
    savePlan(body, path, generate.dataset.planId ? 'PUT' : 'POST');
  } catch(error) { feedback.hidden = false; feedback.textContent = error.message; }
});
adoptLegacy?.addEventListener('click', () => {
  const code = document.querySelector('#code-target'), theory = document.querySelector('#theory-target');
  const body = {plan_date:generate.dataset.date,code_target:Number(code.value),theory_target:Number(theory.value),
    module_quotas:{},theory_scope:scopes(),theory_catalog_version:generate.dataset.catalogVersion,
    adopt_legacy:true,expected_batch:adoptLegacy.dataset.batchKey};
  savePlan(body, `/api/plans/${generate.dataset.planId}`, 'PUT');
});
showSavedTasks();

async function restoreToday() {
  if (ready || learningStore.get(`learning-plan-${generate.dataset.date}`)) return;
  const unlock = lockControls([generate]);
  try {
    const data = await requestJSON('/api/practice/restore', {method:'POST', headers:{'X-Requested-With':'learning-practice'}});
    if (data.batch) {
      await applyPlan(data.batch);
      feedback.hidden = false;
      feedback.textContent = '已恢复今天确认的题单和进度。';
    }
  } catch (error) {
    feedback.hidden = false; feedback.textContent = error.message;
    const retry = document.createElement('button'); retry.textContent = '重新读取今日题单'; retry.onclick = restoreToday; feedback.append(retry);
  } finally { unlock(); }
}
restoreToday();

async function refreshToday() {
  try {
    const data = await requestJSON('/api/practice/current', {cache:'no-store'});
    await applyPlan(data.batch);
  } catch (error) {
    feedback.hidden = false;
    feedback.textContent = `重新读取今日题单失败：${error.message}`;
  }
}
window.addEventListener('pageshow', refreshToday);
window.addEventListener('focus', refreshToday);
document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshToday(); });
window.addEventListener('learning-practice-queue-changed', refreshToday);
