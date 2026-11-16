const card = document.querySelector("[data-task-id]");
const result = document.querySelector("#result");
const taskId = card.dataset.taskId;
const storageKey = `learning-submit-${taskId}`;
const theoryRoot = document.querySelector('#theory-design');
let theoryPractice;
const questionText = document.querySelector('#question-content');
const questionFallback = questionText.textContent;
if (card.dataset.variant === 'true') renderModelText(questionText, questionFallback);
const loadQuestionMaterials = () => requestJSON(`/api/questions/${card.dataset.questionId}/versions/${card.dataset.questionVersion}/prompt-materials`)
  .then(data => learningMaterials.render(questionText, data.materials,
    blockId => `/api/tasks/${taskId}/materials/${encodeURIComponent(blockId)}`, questionFallback))
  .catch(() => learningMaterials.showLoadFailure(questionText, loadQuestionMaterials));
loadQuestionMaterials();
// Keep the existing code-note key so pre-upgrade drafts remain notes.
const primaryInput = document.querySelector(card.dataset.questionType === 'code' ? '#note' : '#answer,#note');
const draft = bindDraft(primaryInput, `learning-draft-${taskId}`);
const noteKey = `learning-note-draft-${taskId}`;
const noteDraft = bindDraft(card.dataset.questionType === 'theory' ? document.querySelector('#note') : null, noteKey);
const codeAnswerKey = `learning-code-answer-draft-${taskId}`;
const codeAnswerDraft = bindDraft(card.dataset.questionType === 'code' ? document.querySelector('#answer') : null, codeAnswerKey);
// A recovered older submission must not erase edits made after its response was lost.
const remainingDraft = learningStore.get(`learning-draft-${taskId}`);
for (const [key, value, heading] of [
  [`learning-draft-${taskId}`, remainingDraft, '提交后修改的草稿（尚未保存到作答，可复制另存）'],
  [noteKey, learningStore.get(noteKey), '提交后修改的备注（尚未保存，可复制另存）'],
  [codeAnswerKey, learningStore.get(codeAnswerKey), '以前填写的代码或解题过程草稿（保留，可复制另存）']
]) {
  if ((['completed','cancelled'].includes(card.dataset.taskStatus) || (key === codeAnswerKey && !document.querySelector('#answer')))
      && typeof value === 'string' && value.trim()) {
    const section = document.createElement('section'), label = document.createElement('label');
    const text = document.createElement('textarea'), clear = document.createElement('button');
    section.className = 'panel'; section.id = key === codeAnswerKey ? 'remaining-code-answer-draft' : key === noteKey ? 'remaining-note-draft' : 'remaining-draft';
    label.textContent = heading;
    text.value = value; text.readOnly = true; text.rows = 5;
    clear.textContent = '我已另存，清除这份草稿';
    clear.onclick = () => {
      if (learningStore.get(key) !== value) {
        clear.textContent = '草稿已在其他页面更新，请刷新后核对';
        clear.disabled = true;
        return;
      }
      learningStore.remove(key); section.remove();
    };
    label.append(text); section.append(label, clear); result.before(section);
  }
}
let starting;
try {
  const legacy = JSON.parse(sessionStorage.getItem(storageKey) || 'null');
  const legacyValues = legacy?.values || legacy?.body;
  if (legacyValues && (legacyValues.answer_text || legacyValues.code_self_result || legacy.path?.endsWith('/unable-submit'))) {
    learningStore.set(storageKey, {path:legacy.path, values:legacyValues, key:legacy.key});
  }
  sessionStorage.removeItem(storageKey);
  const pending = learningStore.get(storageKey);
  if (pending && card.dataset.taskStatus !== "completed" && typeof remainingDraft !== 'string') {
    const input = primaryInput;
    if (input) input.value = card.dataset.questionType === 'theory'
      ? pending.values.answer_text ?? '' : pending.values.note ?? '';
  }
  if (pending && card.dataset.taskStatus !== 'completed' && card.dataset.questionType === 'theory'
      && typeof learningStore.get(noteKey) !== 'string') {
    const note = document.querySelector('#note');
    if (note) note.value = pending.values.note ?? '';
  }
  if (pending && card.dataset.taskStatus !== 'completed' && card.dataset.questionType === 'code'
      && typeof learningStore.get(codeAnswerKey) !== 'string') {
    const answer = document.querySelector('#answer');
    if (answer) answer.value = pending.values.answer_text ?? '';
  }
} catch { show("无法恢复上次未确认的提交，请检查浏览器存储设置。"); }

function show(value) {
  result.hidden = false;
  result.textContent = typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

async function request(path, body, key) {
  const headers = {"Content-Type": "application/json", "X-Requested-With": "learning-practice"};
  if (key) headers["Idempotency-Key"] = key;
  return requestJSON(path, {method: "POST", headers, body: JSON.stringify(body)});
}

async function ensureStarted() {
  if (card.dataset.taskStatus === "completed") return;
  if (theoryPractice) return theoryPractice.ensure();
  if (!starting) starting = request(`/api/tasks/${taskId}/attempts`, {
    entry_mode: "web", started_at: new Date().toISOString()
  }).catch(error => { starting = null; throw error; });
  await starting;
}

// Opening an unstarted practice freezes its version; explicit redraws can retire it.
if (card.dataset.taskStatus === 'pending' && !theoryRoot) ensureStarted().catch(error => show(error.message));

function afterSubmission() {
  if (!card.dataset.reviewReturn) { location.reload(); return; }
  const back = new URL(card.dataset.reviewReturn, location.origin);
  back.searchParams.set('saved_task', taskId);
  location.assign(back.href);
}

async function submit(path, values, preserveDraft=false) {
  if ((values.code_self_result === 'cannot_solve' || preserveDraft) && values.mastery_level === 'proficient') {
    show('熟练与暂时不会不一致，请先调整掌握程度。');
    return;
  }
  if (card.dataset.questionType === 'theory' && 'answer_text' in values && !values.answer_text.trim()) {
    show('请先填写回答，再保存。');
    return;
  }
  if (values.code_self_result === 'cannot_solve' || preserveDraft) {
    const conflict = document.querySelector('#review-basis-choice');
    if (conflict) {
      const choice = conflict.querySelector('input[name="review-choice"]:checked')?.value;
      if (!choice) { show('请先选择保留旧复习版本，或改用本次题目版本。'); return; }
      values.review_choice = choice;
      values.expected_review_round_id = conflict.dataset.reviewRoundId;
    }
  }
  const buttons = document.querySelectorAll("[data-code-result],#submit-theory");
  const unlock = lockControls([...buttons, document.querySelector('#submit-unable'), document.querySelector('#answer'), document.querySelector('#note'), document.querySelector('#mastery-level')]);
  try {
    await ensureStarted();
    const old = learningStore.get(storageKey);
    await savedRequest(storageKey, path, {...values, entry_mode:'web',
      submitted_at:old?.values.submitted_at || new Date().toISOString()});
    const savedPrimary = card.dataset.questionType === 'code' ? values.note : values.answer_text;
    if (!preserveDraft && savedPrimary !== undefined) draft.clear(savedPrimary);
    if ('note' in values) noteDraft.clear(values.note);
    if (card.dataset.questionType === 'code' && 'answer_text' in values) codeAnswerDraft.clear(values.answer_text);
    afterSubmission();
  } catch (error) {
    show(error.definitelyRejected ? `没有保存：${error.message}` : `提交未确认：${error.message}`);
    if (error.pending) offerSubmissionRecovery(error.pending);
  } finally {
    unlock();
  }
}

function offerSubmissionRecovery(pending) {
  show('上次提交结果未确认。请先恢复原提交，当前新输入仍会保留。');
  const retry = document.createElement('button'); retry.textContent = '重试上次提交';
  retry.onclick = async () => {
    retry.disabled = true;
    try {
      await savedRequest(storageKey, pending.path, pending.values, pending.method || 'POST');
      const savedPrimary = card.dataset.questionType === 'code' ? pending.values.note : pending.values.answer_text;
      if (!pending.path.endsWith('/unable-submit') && savedPrimary !== undefined) draft.clear(savedPrimary);
      if ('note' in pending.values) noteDraft.clear(pending.values.note);
      if (card.dataset.questionType === 'code' && 'answer_text' in pending.values) codeAnswerDraft.clear(pending.values.answer_text);
      afterSubmission();
    } catch (error) {
      show(error.message);
      if (error.pending) offerSubmissionRecovery(error.pending);
    } finally { retry.disabled = false; }
  };
  result.append(document.createElement('br'), retry);
}

function syncUnableChoice() {
  const proficient = document.querySelector('#mastery-level')?.value === 'proficient';
  const unable = [...document.querySelectorAll('[data-code-result]')].filter(button => button.dataset.codeResult === 'cannot_solve');
  const theoryUnable = document.querySelector('#submit-unable');
  if (theoryUnable) unable.push(theoryUnable);
  for (const button of unable) {
    button.disabled = proficient;
    button.dataset.levelConflict = String(proficient);
  }
  const hint = document.querySelector('#mastery-submit-hint');
  if (hint) {
    hint.textContent = proficient ? '已选熟练；如需提交不会，请先调整掌握程度。' : '';
    hint.hidden = !proficient;
  }
  if (proficient) document.querySelector('#mastery-choice')?.setAttribute('open', '');
}
document.querySelector('#mastery-level')?.addEventListener('change', syncUnableChoice);
syncUnableChoice();
const pendingSubmission = learningStore.get(storageKey);
if (theoryRoot) {
  const oldAnswer = remainingDraft || pendingSubmission?.values.answer_text;
  const oldNote = learningStore.get(noteKey) || pendingSubmission?.values.note;
  theoryPractice = bindTheoryPractice(theoryRoot, {taskId, afterSubmission,
    legacyDraft:oldAnswer || oldNote || pendingSubmission ? {answer:oldAnswer, note:oldNote} : null,
    onOriginal() { if (pendingSubmission) offerSubmissionRecovery(pendingSubmission); }
  });
} else if (pendingSubmission) offerSubmissionRecovery(pendingSubmission);

for (const button of document.querySelectorAll("[data-code-result]")) {
  button.addEventListener("click", () => {
    const level = document.querySelector('#mastery-level')?.value || null;
    submit(`/api/tasks/${taskId}/code-submit`, {
      code_self_result: button.dataset.codeResult, note: document.querySelector("#note").value,
      mastery_level: level
    });
  });
}
document.querySelector("#submit-theory")?.addEventListener("click", () => submit(
  `/api/tasks/${taskId}/theory-submit`, {answer_text: document.querySelector("#answer").value,
    note:document.querySelector('#note')?.value || '',
    ...(document.querySelector('#mastery-level')?.value ? {mastery_level:document.querySelector('#mastery-level').value} : {})}
));
document.querySelector('#submit-unable')?.addEventListener('click', () => {
  const level = document.querySelector('#mastery-level')?.value;
  if (!level) { show('请先选择当前掌握程度。'); return; }
  submit(`/api/tasks/${taskId}/unable-submit`, {mastery_level:level, note:document.querySelector('#note')?.value || ''}, true);
});

actionMastery();

function actionMastery() {
  const button=document.querySelector('#save-mastery'), select=document.querySelector('#mastery-edit');
  if (!button || !select) return;
  const status=document.querySelector('#mastery-status');
  const requestKey=`learning-mastery-${taskId}`, draftKey=`learning-mastery-draft-${taskId}`;
  const path=`/api/tasks/${taskId}/mastery`;
  const draftLevel=tabLearningStore.get(draftKey);
  const displayLevel = draftLevel === 'vague' ? 'partial' : draftLevel;
  if (['unknown','partial','proficient'].includes(displayLevel) && displayLevel !== select.value) select.value=displayLevel;
  else if (draftLevel && !learningStore.get(requestKey)) tabLearningStore.remove(draftKey);
  const refresh=() => {
    const pending=learningStore.get(requestKey);
    button.textContent=pending ? '恢复上次掌握程度保存' : '保存掌握程度';
    if (pending || tabLearningStore.get(draftKey)) {
      document.querySelector('#mastery-options')?.setAttribute('open', '');
      document.querySelector('#practice-tools')?.setAttribute('open', '');
    }
    if (status) {
      status.textContent=pending
        ? '上次保存结果未确认。点击恢复会提交原选择；当前新选择暂不提交。'
        : tabLearningStore.get(draftKey) ? '当前选择尚未保存。' : '';
      status.hidden=!status.textContent;
    }
  };
  select.addEventListener('change', () => { tabLearningStore.set(draftKey, select.value); refresh(); });
  refresh();
  button.addEventListener('click', async () => {
    const pending=learningStore.get(requestKey);
    if (!pending && !select.value) { show('请选择掌握程度，再保存。'); return; }
    const unlock=lockControls([button,select]);
    const values=pending?.values || {mastery_level:select.value,
      expected_mastery_id:select.dataset.currentId || null};
    try {
      await savedRequest(requestKey, pending?.path || path, values, pending?.method || 'PUT');
      if (tabLearningStore.get(draftKey) === values.mastery_level) tabLearningStore.remove(draftKey);
      location.reload();
    } catch(error) {
      show(error.definitelyRejected ? `没有保存：${error.message}` : `保存结果未确认：${error.message}`);
      if (error.status === 409 && error.definitelyRejected) location.reload();
    } finally { refresh(); unlock(); }
  });
}

function action(selector, operation) {
  const button = document.querySelector(selector);
  button?.addEventListener("click", async () => {
    const controls = ['#run-evaluation','#reevaluate'].includes(selector) ? document.querySelectorAll('#run-evaluation,#reevaluate') : [button];
    const unlock = lockControls(controls);
    try { await operation(button); } catch (error) {
      show(error.message);
      if (selector === '#correct-evaluation') {
        if (error.pending) show('这次评价的结果尚未确认。点击“重试上次评价”恢复原提交，当前选择暂不生效。');
        if (error.status === 409) await refreshEvaluationState();
      }
    }
    finally {
      if (selector === '#correct-evaluation') button.textContent = learningStore.get(`learning-evaluation-${button.dataset.attemptId}`) ? '重试上次评价' : '采用我的评价';
      unlock();
    }
  });
}

action("#show-reference", async button => {
  if (!button.dataset.recordId && card.dataset.taskStatus !== 'cancelled') await ensureStarted();
  const data = await request(`/api/tasks/${taskId}/expose-answer`, {
    exposed_at: new Date().toISOString(),
    include_saved: card.dataset.questionType === 'theory',
    ...(button.dataset.recordId ? {record_id:button.dataset.recordId} : {})
  });
  const reference = document.querySelector("#reference-text");
  const media = document.querySelector("#reference-media");
  media.replaceChildren();
  const rendered = learningMaterials.render(reference, data.materials,
    blockId => `/api/tasks/${taskId}/materials/${encodeURIComponent(blockId)}`,
    data.reference_text || '参考材料不足');
  if (!rendered) {
    if (card.dataset.variant === 'true') renderModelText(reference, data.reference_text || '参考材料不足');
    else reference.textContent = data.reference_text || '参考材料不足';
  }
  if (data.reference_correction) {
    const correction = document.createElement('section'), title = document.createElement('h4'), text = document.createElement('div');
    title.textContent = '本版本的参考校正'; text.textContent = data.reference_correction.content;
    correction.append(title, text);
    for (const source of data.reference_correction.sources) {
      appendReferenceSource(correction, source);
    }
    media.append(correction);
  }
  const saved = data.saved_record;
  const savedSection = document.querySelector('#practice-saved-answer');
  if (savedSection) {
    const answer = saved?.theory_design ? theoryPracticeSavedText(saved.theory_design) : saved?.answer_text;
    document.querySelector('#practice-saved-date').textContent = answer ? saved.activity_date || '' : '';
    document.querySelector('#practice-saved-body').textContent = [
      answer, ...(answer ? saved.evaluations.map(evaluationText) : [])
    ].filter(Boolean).join('\n\n');
    savedSection.hidden = !answer;
  }
  document.querySelector("#reference").hidden = false;
});

function evaluationText(value) {
  const labels = {aligned:'通过',needs_review:'需要复习',unable_to_assess:'依据不足'};
  let feedback = '';
  if (value.raw_json) {
    try {
      const data = JSON.parse(value.raw_json);
      feedback = [data.brief_feedback, ...(data.missing_points || []), ...(data.errors || [])].filter(Boolean).join('\n');
    } catch { /* Legacy feedback may have no structured text. */ }
  }
  return `${labels[value.verdict] || value.verdict}${value.adopted ? '（当前采用）' : '（保留记录）'}${value.corrected_by_user ? ' · 人工评价' : ''}\n${feedback}`;
}
action("#show-saved", async button => {
  const query = new URLSearchParams({attempt_id:button.dataset.attemptId, note_only:'true'});
  const data = await request(`/api/tasks/${taskId}/saved-answer?${query}`, {});
  const note = document.querySelector('#saved-note');
  note.textContent = data.note || '本次未填写备注。';
  note.hidden = false;
});
const correctionButton = document.querySelector('#correct-evaluation');
if (correctionButton && learningStore.get(`learning-evaluation-${correctionButton.dataset.attemptId}`)) {
  correctionButton.textContent = '重试上次评价';
  document.querySelector('#evaluation-options')?.setAttribute('open', '');
}
action("#correct-evaluation", async button => {
  const key = `learning-evaluation-${button.dataset.attemptId}`;
  const pending = learningStore.get(key);
  await savedRequest(key, `/api/attempts/${button.dataset.attemptId}/evaluation`, pending?.values || {
    verdict: document.querySelector("#manual-verdict").value,
    expected_adoption: button.dataset.adoptionId || null
  });
  show('已采用你的评价，复习进度已重新计算。');
  await refreshEvaluationState();
});

async function refreshEvaluationState() {
  try {
    const html = new DOMParser().parseFromString(await requestText(location.pathname), 'text/html');
    for (const id of ['evaluation-summary','review-credit','evaluation-job-state','review-membership']) {
      const current = document.getElementById(id), updated = html.getElementById(id);
      if (current) { current.textContent = updated?.textContent || ''; current.hidden = !updated; }
    }
    const correction = document.querySelector('#correct-evaluation');
    if (correction) correction.dataset.adoptionId = html.querySelector('#correct-evaluation')?.dataset.adoptionId || '';
    const retry = document.querySelector('#run-evaluation');
    if (retry) {
      const updated = html.querySelector('#run-evaluation');
      retry.hidden = !updated;
      if (updated) { retry.dataset.jobId = updated.dataset.jobId; retry.textContent = updated.textContent; }
    }
  } catch {
    result.append(document.createTextNode('\n记录已保存，但页面状态未刷新。可刷新页面核对。'));
  }
}
