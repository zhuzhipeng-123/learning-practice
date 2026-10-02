for (const button of document.querySelectorAll('[data-classic-question]')) {
  const path = `/api/questions/${button.dataset.classicQuestion}/classic`;
  const storageKey = `learning-classic-${button.dataset.classicQuestion}`;
  const status = button.closest('[data-classic-entry]').querySelector('[data-classic-status]');
  const showState = isClassic => {
    button.dataset.classicState = isClassic ? '1' : '0';
    button.setAttribute('aria-pressed', String(isClassic));
    button.textContent = isClassic ? '取消经典标记' : '标为经典面试题';
  };
  if (learningStore.get(storageKey)) {
    button.textContent = '恢复上次经典标记';
    status.textContent = '上次保存结果未确认，可按原请求恢复。';
  }
  button.addEventListener('click', async () => {
    const pending = learningStore.get(storageKey);
    const values = pending?.values || {is_classic:button.dataset.classicState !== '1',
      expected_is_classic:button.dataset.classicState === '1'};
    button.disabled = true;
    status.textContent = '正在保存经典标记…';
    let saved = false, reloadRequired = false;
    try {
      const result = await savedRequest(storageKey, path, values);
      saved = true;
      const current = await requestJSON(path);
      showState(current.is_classic);
      status.textContent = result.is_classic === current.is_classic ?
        (current.is_classic ? '已标为经典面试题。' : '已取消经典标记。') :
        '原请求已恢复；另一页面后来更改了标记，现显示最新状态。';
    } catch (error) {
      if (saved) {
        status.textContent = '保存已确认，但读取最新标记失败；请刷新此页核对。';
        reloadRequired = true;
      } else if (error.pending) {
        button.textContent = '恢复上次经典标记';
        status.textContent = `${error.message} 再次点击会恢复原请求。`;
      } else if (error.status === 409) {
        try { showState((await requestJSON(path)).is_classic); }
        catch { reloadRequired = true; }
        status.textContent = error.message;
      } else status.textContent = error.message;
    } finally { button.disabled = reloadRequired; }
  });
}
