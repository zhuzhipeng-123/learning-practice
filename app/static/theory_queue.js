(() => {
  const selector = '[data-design-pending]';
  let timer, refreshing = false;

  async function paint(row) {
    const id = encodeURIComponent(row.dataset.taskId);
    try {
      const state = await requestJSON('/api/tasks/' + id + '/theory-design', {cache:'no-store'});
      if (!row.isConnected) return;
      if (!state.presentation && ['queued', 'running'].includes(state.status) && !state.error_code) return;
      delete row.dataset.designPending;
      const status = row.querySelector('.task-design-status');
      const questions = state.public?.parts;
      if (questions?.length) {
        row.querySelector('h3').textContent = questions[0].question;
        status.textContent = questions.length > 1 ? '已整理 · ' + questions.length + ' 个小问' : '已整理';
      } else if (state.presentation === 'original') {
        status.textContent = '本次沿用原题作答';
      } else if (state.error_code === 'original_kept') {
        status.textContent = '模型已检查 · 保留原题';
      } else if (['failed', 'interrupted', 'cancelled'].includes(state.status) || (state.status === 'queued' && state.error_code)) {
        status.textContent = '问法整理未完成 · 可按原题练习';
      } else if (state.error_code === 'source_unavailable') {
        status.textContent = '参考材料暂不支持整理 · 可按原题练习';
      } else {
        status.textContent = '暂按原题作答';
      }
    } catch {
      if (!row.isConnected) return;
      delete row.dataset.designPending;
      row.querySelector('.task-design-status').textContent = '暂时读不到整理状态 · 打开后查看';
    }
  }

  function schedule() {
    const notice = document.querySelector('[data-theory-background]');
    if (notice) notice.hidden = !notice.parentElement.querySelector(selector);
    if (timer != null || refreshing || document.hidden || !document.querySelector(selector)) return;
    timer = setTimeout(async () => {
      timer = null;
      if (document.hidden) return;
      refreshing = true;
      try {
        const rows = [...document.querySelectorAll(selector)];
        for (let index = 0; index < rows.length; index += 4) {
          await Promise.all(rows.slice(index, index + 4).filter(row => row.isConnected).map(paint));
        }
      } finally {
        refreshing = false;
        schedule();
      }
    }, 1800);
  }

  const observer = new MutationObserver(schedule);
  observer.observe(document.querySelector('main'), {childList:true, subtree:true});
  document.addEventListener('visibilitychange', schedule);
  schedule();
})();
