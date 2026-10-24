(() => {
const root = document.querySelector('#module-settings');
if (!root) return;
const forms = [...root.querySelectorAll('[data-plugin-module]')];
const latestOutput = root.querySelector('#module-settings-output');
const refreshButton = root.querySelector('#module-settings-refresh');
let state = JSON.parse(root.querySelector('#module-state').textContent), readRevision = 0;
const refreshNeeded = new Set();
const editRevisions = new Map();
const requestKey = id => `learning-module-${id}`;
const draftKey = id => `learning-module-draft-${id}`;
const pathFor = id => `/api/modules/${encodeURIComponent(id)}`;
function validPending(id, pending) {
  return pending && pending.path === pathFor(id) && (!pending.method || pending.method === 'POST') &&
    typeof pending.values?.desired_enabled === 'boolean' && Number.isInteger(pending.values.expected_revision) && pending.values.expected_revision > 0;
}
function sync(form) {
  const id = form.dataset.pluginModule, item = state.modules.find(module => module.id === id);
  if (!item) return;
  const choice = form.querySelector('[name="desired_enabled"]');
  const pending = learningStore.get(requestKey(id));
  if (pending) {
    root.setAttribute?.('open','');
    form.closest?.('details')?.setAttribute('open','');
  }
  const retry = form.querySelector('[data-module-retry]'), save = form.querySelector('[data-module-save]');
  retry.hidden = !pending; save.disabled = Boolean(pending) || refreshNeeded.has(id);
  const blocking = item.impact[choice.checked ? 'on' : 'off'].map(module => module.label);
  const optional = choice.checked ? [] : item.optional_dependents.map(module => module.label);
  const notes = [];
  if (!item.code_present) notes.push('模块代码缺失，放回代码并正常重启后才能使用；已保存数据保留。');
  if (item.status === 'dependency_blocked') {
    const required = item.required_modules.filter(module => !state.modules.find(current => current.id === module.id)?.next_enabled);
    notes.push(required.length ? `请先检查必需模块：${required.map(module => module.label).join('、')}。` : '必需能力不完整，请检查模块代码与依赖。');
  }
  if (blocking.length) notes.push(`下次启动也将不可用：${blocking.join('、')}。`);
  if (optional.length) notes.push(`这些模块的部分功能会受影响：${optional.join('、')}。`);
  if (choice.checked !== item.desired_enabled) notes.push('当前选择尚未保存。');
  if (pending) notes.push('有一次保存结果尚未确认；先恢复原请求，当前新选择会保留。');
  if (refreshNeeded.has(id)) notes.push('配置已保存，请读取最新状态后再保存新的选择。');
  form.querySelector('[data-module-impact]').textContent = notes.join(' ');
}
function render() {
  root.querySelector('#module-restart-notice').hidden = !state.restart_required;
  for (const form of forms) {
    const id = form.dataset.pluginModule, item = state.modules.find(module => module.id === id);
    if (!item) continue;
    form.dataset.revision = String(item.revision);
    form.querySelector('[data-module-state]').textContent = item.status_label;
    form.querySelector('[data-module-current]').textContent = `当前：${item.effective_enabled ? '已启用' : '未启用'} · 下次启动：${item.next_enabled ? '启用' : '不启用'}`;
    form.querySelector('[data-module-jobs]').textContent = `排队 ${item.jobs.queued} · 运行 ${item.jobs.running} · 已暂停 / 待检查 ${item.jobs.paused}`;
    form.querySelector('[data-module-data]').textContent = `已登记 ${item.saved_tables} 张数据表、${item.saved_assets} 份历史资产；停用后保留。`;
    const draft = tabLearningStore.get(draftKey(id));
    form.querySelector('[name="desired_enabled"]').checked = typeof draft === 'boolean' ? draft : item.desired_enabled;
    sync(form);
  }
}
async function readLatest() {
  const revision = ++readRevision;
  const value = await requestJSON('/api/modules');
  if (revision !== readRevision) return;
  state = value; refreshNeeded.clear(); render();
}
for (const form of forms) {
  const id = form.dataset.pluginModule, output = form.querySelector('[data-module-output]');
  const input = form.querySelector('[name="desired_enabled"]');
  input.addEventListener('change', () => {
    editRevisions.set(id, (editRevisions.get(id) || 0) + 1);
    tabLearningStore.set(draftKey(id), input.checked); sync(form);
  });
  async function save(recover) {
    const pending = learningStore.get(requestKey(id));
    if (recover && !validPending(id, pending)) { output.textContent = '本机待恢复请求格式有误。请读取最新状态核对，原请求未被替换。'; return; }
    const values = recover ? pending.values : {desired_enabled:input.checked, expected_revision:Number(form.dataset.revision)};
    const editRevision = editRevisions.get(id) || 0;
    const unlock = lockControls(form.querySelectorAll('button'));
    let saved = false;
    try {
      const result = await savedRequest(requestKey(id), pathFor(id), values);
      saved = true;
      if (!recover && input.checked === values.desired_enabled && (editRevisions.get(id) || 0) === editRevision) {
        tabLearningStore.remove(draftKey(id));
      }
      await readLatest();
      const current = state.modules.find(item => item.id === id);
      output.textContent = current.revision > result.revision
        ? '已恢复原保存记录；此后配置已有更新，下面显示最新状态，未保存选择仍保留。'
        : '模块选择已保存。下次正常启动时生效，当前功能保持本次启动状态。';
    } catch (error) {
      if (saved) { refreshNeeded.add(id); output.textContent = '模块选择已保存，但最新状态读取失败。请点击“读取最新状态”核对；新选择仍保留。'; }
      else output.textContent = error.definitelyRejected ? `没有保存：${error.message}` : `保存结果未确认：${error.message}`;
    } finally { unlock(); sync(form); }
  }
  form.addEventListener('submit', event => { event.preventDefault(); save(false); });
  form.querySelector('[data-module-retry]').addEventListener('click', () => save(true));
}
refreshButton.addEventListener('click', async () => {
  const unlock = lockControls([refreshButton]);
  try { await readLatest(); latestOutput.textContent = '已读取当前状态；未保存选择和待恢复请求保留。'; }
  catch (error) { latestOutput.textContent = error.message; }
  finally { unlock(); }
});
window.addEventListener('storage', () => forms.forEach(sync));
render();
})();
