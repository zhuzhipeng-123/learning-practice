(() => {
  const output = document.querySelector('#practice-queue-operation');
  const storageKey = 'learning-practice-queue-action';
  let sending = false;
  function button(label, action) {
    const control = document.createElement('button');
    control.type = 'button'; control.textContent = label;
    control.addEventListener('click', action); output.append(control);
  }
  function show(message) {
    output.hidden = false; output.textContent = message;
    output.scrollIntoView({block:'nearest'});
  }
  function recover() {
    const pending = learningStore.get(storageKey);
    if (!pending) return false;
    const recovering = pending.path === '/api/practice/recover';
    show(recovering ? '上次找回待练的结果尚未确认，草稿仍保留。' : `上次放弃 ${pending.values.tasks.length} 题的结果尚未确认，草稿仍保留。`);
    button(recovering ? '恢复上次找回请求' : '恢复上次放弃', () => send(pending.values, pending.path));
    return true;
  }
  async function send(body, path='/api/practice/abandon') {
    if (sending) return;
    sending = true;
    output.querySelectorAll('button').forEach(control => { control.disabled = true; });
    show(path === '/api/practice/recover' ? '正在找回原任务与进度…' : '正在确认放弃所选练习…');
    try {
      const result = await savedRequest(storageKey, path, body);
      if (path === '/api/practice/recover') {
        location.assign(`/practice/${result.task_ids[0]}`);
        return;
      }
      show(`已放弃 ${result.task_ids.length} 题。放弃不算练习，从未提交的题仍是新题；草稿和原有记录保留。`);
      window.dispatchEvent(new CustomEvent('learning-practice-queue-changed'));
    } catch (error) {
      if (error.pending) recover();
      else {
        show(error.message);
        button('重新读取待练状态', () => window.dispatchEvent(new CustomEvent('learning-practice-queue-changed')));
      }
    } finally { sending = false; }
  }
  document.addEventListener('click', event => {
    const control = event.target.closest('[data-abandon-task],[data-abandon-batch],[data-recover-task]');
    if (!control || sending || recover()) return;
    if (control.dataset.recoverTask) {
      const row = control.closest('.task-row');
      const body = {id:control.dataset.recoverTask, cancelled_at:row.dataset.cancelledAt || null};
      show('找回这次未提交的练习？将继续原题目版本与原进度，不会自动记为已练。若已有同题待练任务，将保留已有任务并拒绝重复安排。');
      button('确认找回并继续', () => send(body, '/api/practice/recover'));
      button('暂不找回', () => { output.hidden = true; });
      return;
    }
    const rows = control.dataset.abandonTask
      ? [control.closest('.task-row')]
      : [...control.closest('[data-practice-batch]').querySelectorAll('.task-row')];
    const tasks = rows.filter(row => ['pending','in_progress'].includes(row.dataset.taskStatus))
      .map(row => ({id:row.dataset.taskId, status:row.dataset.taskStatus, cancelled_at:row.dataset.cancelledAt || null}));
    if (!tasks.length) return;
    if (tasks.length > 200) { show('一次最多放弃200题，请分批选择。'); return; }
    show(`确定放弃这 ${tasks.length} 题？这只取消待练安排，不算练习或不会；草稿仍保留，该题尚未结束的面试会结束。`);
    button('确认放弃', () => send({tasks}));
    button('继续保留', () => { output.hidden = true; });
  });
  recover();
})();
