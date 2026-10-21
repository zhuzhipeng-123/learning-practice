const candidateKey = id => `learning-candidate-${id}`;
const candidatePath = (id, action) => `/api/candidates/${encodeURIComponent(id)}/${action}`;
const candidateIndexKey = 'learning-candidate-pending-index';

function candidateIndex() {
  const items = learningStore.get(candidateIndexKey);
  return Array.isArray(items) ? items.filter(item => item &&
    typeof item.id === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(item.id)) : [];
}

function rememberCandidate(id, label) {
  const items = candidateIndex().filter(item => item.id !== id);
  items.push({id, label: String(label || '').trim().slice(0, 120)});
  learningStore.set(candidateIndexKey, items);
}

function forgetCandidate(id) {
  const items = candidateIndex().filter(item => item.id !== id);
  if (items.length) learningStore.set(candidateIndexKey, items);
  else learningStore.remove(candidateIndexKey);
}

function pendingCandidate(id) {
  const pending = learningStore.get(candidateKey(id));
  if (!pending || pending.method !== 'POST') return null;
  if (![candidatePath(id, 'approve'), candidatePath(id, 'reject')].includes(pending.path)) return null;
  return pending;
}

async function submitCandidate(button, pending = null) {
  const id = button.dataset.candidateId || button.dataset.candidateRetry;
  const card = button.closest('.candidate-item');
  const output = button.recoveryOutput || document.querySelector(`[data-candidate-result="${id}"]`);
  const retry = document.querySelector(`[data-candidate-retry="${id}"]`);
  const previous = pendingCandidate(id);
  if (!pending && previous) {
    output.hidden = false;
    output.textContent = '上次操作结果尚未确认，请先重试上次候选操作。';
    if (retry) retry.hidden = false;
    return;
  }
  const choice = document.querySelector(`[data-candidate-match="${id}"]`);
  const action = pending ? pending.path.slice(pending.path.lastIndexOf('/') + 1) : button.dataset.candidateAction;
  const body = pending ? pending.values :
    action === 'reject' ? {} : choice?.value === 'new' ? {as_new: true} : {existing_question_id: choice?.value || null};
  if (!pending && action === 'approve' && choice && !choice.value) {
    output.hidden = false; output.textContent = '请先确认题目身份'; return;
  }
  const controls = card ? card.querySelectorAll('button,select') : [button];
  const unlock = lockControls(controls);
  let resolved = false;
  try {
    if (!pending) rememberCandidate(id, card?.querySelector('summary')?.textContent);
    await savedRequest(candidateKey(id), candidatePath(id, action), body);
    output.hidden = false;
    output.textContent = action === 'approve' ? '已加入题库。' : '已忽略，片段没有变化时不再提醒。';
    resolved = true;
  } catch (error) {
    output.hidden = false;
    output.textContent = error.message + (error.pending ? ' 请重试上次候选操作。' : '');
  } finally {
    unlock();
    if (!pendingCandidate(id)) forgetCandidate(id);
    if (retry) retry.hidden = !pendingCandidate(id);
    if (resolved) controls.forEach(control => {control.disabled = true;});
    if (!card && !pendingCandidate(id)) button.disabled = true;
  }
}

for (const button of document.querySelectorAll('[data-candidate-action]')) {
  button.addEventListener('click', () => submitCandidate(button));
}
for (const button of document.querySelectorAll('[data-candidate-retry]')) {
  const pending = pendingCandidate(button.dataset.candidateRetry);
  button.hidden = !pending;
  if (pending) {
    button.closest('.candidate-item').open = true;
    const output = document.querySelector(`[data-candidate-result="${button.dataset.candidateRetry}"]`);
    output.hidden = false;
    output.textContent = '上次操作结果尚未确认，请重试上次候选操作。';
  }
  button.addEventListener('click', () => {
    const frozen = pendingCandidate(button.dataset.candidateRetry);
    if (frozen) return submitCandidate(button, frozen);
  });
}

const recoverableCandidates = candidateIndex().filter(item => pendingCandidate(item.id));
if (recoverableCandidates.length !== candidateIndex().length) {
  if (recoverableCandidates.length) learningStore.set(candidateIndexKey, recoverableCandidates);
  else learningStore.remove(candidateIndexKey);
}
if (recoverableCandidates.length) document.querySelector('#pending-candidates').open = true;
for (const item of recoverableCandidates) {
  if (document.querySelector(`[data-candidate-retry="${item.id}"]`)) continue;
  const pending = pendingCandidate(item.id);
  const row = document.createElement('div');
  const label = document.createElement('p');
  label.textContent = `${pending.path.endsWith('/approve') ? '确认入题库' : '忽略'}：${item.label || '上次候选'}`;
  const button = document.createElement('button');
  button.type = 'button'; button.textContent = '重试上次候选操作';
  button.dataset.candidateRetry = item.id;
  const output = document.createElement('p');
  output.setAttribute('role', 'status');
  button.recoveryOutput = output;
  button.addEventListener('click', () => {
    const frozen = pendingCandidate(item.id);
    if (frozen) return submitCandidate(button, frozen);
  });
  row.append(label, button, output);
  document.querySelector('#candidate-recovery-list').append(row);
  document.querySelector('#candidate-recovery').hidden = false;
}
