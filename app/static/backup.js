(() => {
const status = document.querySelector('#backup-status');
const download = document.querySelector('#download-backup'), verify = document.querySelector('#verify-backup');
const requestSlot = 'learning-export-request';
function updateDownloadLabel() {
  download.textContent = learningStore.get(requestSlot) ? '恢复上次备份下载' : '下载学习备份';
}
updateDownloadLabel();
async function run(action) {
  const unlock = lockControls([download, verify]);
  try { await action(); } catch (error) { status.textContent = error.message; } finally { unlock(); }
}
download.onclick = () => run(async () => {
  let pending = learningStore.get(requestSlot);
  if (!pending) {
    pending = {key:crypto.randomUUID()};
    learningStore.set(requestSlot, pending);
  }
  status.textContent = '正在打包或恢复上次备份下载…';
  try {
    const blob = await requestBlob('/api/exports', {method:'POST',
      headers:{'X-Requested-With':'learning-practice','Idempotency-Key':pending.key}});
    const url = URL.createObjectURL(blob), link = document.createElement('a');
    link.href = url; link.download = `learning-backup-${document.body.dataset.localDate}.zip`;
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 30000);
    if (learningStore.get(requestSlot)?.key === pending.key) learningStore.remove(requestSlot);
    updateDownloadLabel();
    status.textContent = '备份已生成，已发起下载。可再核验最近一次备份。';
  } catch (error) {
    if (error.definitelyRejected) {
      if (learningStore.get(requestSlot)?.key === pending.key) learningStore.remove(requestSlot);
      updateDownloadLabel();
    } else {
      updateDownloadLabel();
      error.message += ' 点击“恢复上次备份下载”可取回原备份。';
    }
    throw error;
  }
});
verify.onclick = () => run(async () => {
  status.textContent = '正在独立目录核验数据库与附件…';
  await requestJSON('/api/exports/verify', {method:'POST', headers:{'X-Requested-With':'learning-practice'}});
  status.textContent = '核验通过：最近一次备份可读取，当前学习记录未被覆盖。';
});
})();
