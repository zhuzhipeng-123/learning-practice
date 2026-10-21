(() => {
function showNameSettings() {
  const region = document.querySelector('#source-names');
  if (region && window.location.hash === '#source-names') {
    region.closest('details').open = true;region.scrollIntoView({block:'start'});
  }
}
window.addEventListener('hashchange', showNameSettings);showNameSettings();
for (const form of document.querySelectorAll('[data-source-display]')) {
  const id = form.dataset.sourceDisplay, path = `/api/sources/${encodeURIComponent(id)}/display`;
  const key = `learning-source-name-${id}`, draftKey = `learning-source-name-draft-${id}`;
  const input = form.querySelector('[name="alias"]'), output = form.querySelector('[data-source-name-output]');
  const saveButton = form.querySelector('[data-source-name-save]'), retryButton = form.querySelector('[data-source-name-retry]');
  let editRevision = 0, readRevision = 0, refreshNeeded = false;
  const draft = tabLearningStore.get(draftKey);
  if (typeof draft === 'string') input.value = draft;
  function sync() {
    const pending = learningStore.get(key);
    retryButton.hidden = !pending; saveButton.disabled = Boolean(pending) || refreshNeeded;
  }
  input.addEventListener('input', () => {editRevision++;tabLearningStore.set(draftKey, input.value);});
  async function readLatest() {
    const revision = ++readRevision, value = await requestJSON(path);
    if (revision !== readRevision) return null;
    form.dataset.revision = String(value.revision);
    form.querySelector('[data-source-name-title]').textContent = value.label;
    const currentDraft = tabLearningStore.get(draftKey);
    input.value = typeof currentDraft === 'string' ? currentDraft : value.alias;
    refreshNeeded = false; sync();return value;
  }
  async function save(recover) {
    const pending = learningStore.get(key);
    if (recover && (!pending || pending.path !== path || (pending.method && pending.method !== 'POST') ||
        typeof pending.values?.alias !== 'string' || !Number.isInteger(pending.values.expected_revision) || pending.values.expected_revision < 0)) {
      output.textContent = '原名称请求格式无效，请先读取最新名称核对；草稿和原请求保留。';return;
    }
    const values = recover ? pending.values : {alias:input.value, expected_revision:Number(form.dataset.revision)};
    const revision = editRevision, unlock = lockControls(form.querySelectorAll('button'));
    let saved = false;
    try {
      const result = await savedRequest(key, path, values);saved = true;
      if (!recover && editRevision === revision && input.value === values.alias) tabLearningStore.remove(draftKey);
      const latest = await readLatest();
      output.textContent = latest && latest.revision > result.revision
        ? '原名称保存已恢复；此后名称又有更新，当前显示最新记录，未保存草稿保留。'
        : '名称已保存；文档范围与已确认题单保持不变。未提交的新草稿保留。';
    } catch (error) {
      if (saved) {refreshNeeded = true;output.textContent = '名称已保存，但读取最新名称失败。请先读取最新名称，当前草稿保留。';}
      else output.textContent = error.definitelyRejected ? `没有保存：${error.message}` : `保存结果未确认：${error.message} 请恢复上次名称保存。`;
    } finally {unlock();sync();}
  }
  form.addEventListener('submit', event => {event.preventDefault();save(false);});
  retryButton.addEventListener('click', () => save(true));
  form.querySelector('[data-source-name-refresh]').addEventListener('click', async () => {
    const unlock = lockControls(form.querySelectorAll('button'));
    try {await readLatest();output.textContent = '已读取最新名称；未保存草稿与待恢复请求保留。';}
    catch(error) {output.textContent = error.message;}
    finally {unlock();sync();}
  });
  window.addEventListener('storage', sync);sync();
}
})();
