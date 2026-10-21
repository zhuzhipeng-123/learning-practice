(() => {
  const button = document.querySelector('#retry-source-config');
  if (!button) return;
  const status = document.querySelector('#source-config-result');
  button.addEventListener('click', async () => {
    const unlock = lockControls([button]);
    status.hidden = false;
    status.textContent = '正在重新读取本地题源配置…';
    try {
      const result = await requestJSON('/api/sources/bootstrap', {
        method:'POST', headers:{'X-Requested-With':'learning-practice'},
      });
      status.textContent = `配置已重新读取，当前共 ${result.source_count} 个来源。`;
      const link = document.createElement('a');
      link.href = '/sources';
      link.textContent = '刷新查看来源列表 →';
      status.append(document.createElement('br'), link);
    } catch (error) {
      status.textContent = error.definitelyRejected
        ? `${error.message} 请修正本地文件后再次点击。`
        : `${error.message} 请刷新页面核对来源，必要时再点此按钮。`;
    } finally {
      unlock();
    }
  });
})();
