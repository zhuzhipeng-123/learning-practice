document.addEventListener('click', async event => {
  const button = event.target.closest('[data-cancel-task]');
  if (!button) return;
  button.disabled = true;
  try {
    await requestJSON(`/api/tasks/${button.dataset.cancelTask}/cancel`, {
      method:'POST', headers:{'X-Requested-With':'learning-practice'}
    });
    const row = button.closest('.task-row'), parent = row.parentElement;
    row.remove();
    parent.dispatchEvent(new CustomEvent('learning-task-cancelled', {bubbles:true}));
  } catch (error) {
    const status = document.createElement('p'); status.setAttribute('role','status'); status.textContent = error.message;
    button.after(status); button.disabled = false;
  }
});

(() => {
  const output = document.querySelector('#practice-queue-operation');
  const storageKey = 'learning-practice-queue-action';
  let sending = false, dismiss;
  function button(label, action) {
    const control = document.createElement('button');
    control.type = 'button'; control.textContent = label;
    control.addEventListener('click', action); output.append(control);
  }
  function show(text) {
    clearTimeout(dismiss);
    output.hidden = false;
    output.textContent = text;
  }
  function recover() {
    const pending = learningStore.get(storageKey);
    if (!pending) return false;
    const recovering = pending.path === '/api/practice/recover';
    show(recovering ? '上次找回待练的结果尚未确认，草稿仍保留。' : `上次放弃 ${pending.values.tasks.length} 题的结果尚未确认，草稿仍保留。`);
    button(recovering ? '恢复上次找回请求' : '恢复上次放弃', () => send(pending.values, pending.path));
    return true;
  }
  async function send(body, path='/api/practice/abandon', control) {
    if (sending) return;
    sending = true;
    if (control) control.disabled = true;
    show(path === '/api/practice/recover' ? '正在找回原任务与进度…' : '正在移出所选练习…');
    try {
      const result = await savedRequest(storageKey, path, body);
      if (path === '/api/practice/recover') {
        location.assign(`/practice/${result.task_ids[0]}`);
        return;
      }
      const removed = new Set(result.task_ids);
      for (const row of document.querySelectorAll('.task-row[data-task-id]')) {
        if (removed.has(row.dataset.taskId)) row.remove();
      }
      show(`已放弃 ${removed.size} 题。`);
      dismiss = setTimeout(() => { output.hidden = true; }, 3500);
      window.dispatchEvent(new CustomEvent('learning-practice-queue-changed'));
    } catch (error) {
      if (error.pending) recover();
      else {
        show(error.message);
        button('重新读取待练状态', () => window.dispatchEvent(new CustomEvent('learning-practice-queue-changed')));
      }
    } finally {
      sending = false;
      if (control) control.disabled = false;
    }
  }
  document.addEventListener('click', event => {
    const control = event.target.closest('[data-abandon-task],[data-abandon-batch]');
    if (!control || sending || recover()) return;
    const rows = control.dataset.abandonTask
      ? [control.closest('.task-row')]
      : [...control.closest('[data-practice-batch]').querySelectorAll('.task-row')];
    const tasks = rows.filter(row => ['pending','in_progress'].includes(row.dataset.taskStatus))
      .map(row => ({id:row.dataset.taskId, status:row.dataset.taskStatus, cancelled_at:row.dataset.cancelledAt || null}));
    if (!tasks.length) return;
    if (tasks.length > 200) { show('一次最多放弃200题，请分批选择。'); return; }
    return send({tasks}, '/api/practice/abandon', control);
  });
  recover();
})();
