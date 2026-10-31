(() => {
  function disclosed(region) {
    for (let owner = region.closest('details'); owner; owner = owner.parentElement?.closest('details')) {
      if (!owner.open) return false;
    }
    return true;
  }
  async function read(region) {
    if (!disclosed(region)) return;
    if (region.dataset.loading === 'true' || region.dataset.loaded === 'true') return;
    region.dataset.loading = 'true';
    const content = region.querySelector('[data-note-content]');
    const retry = region.querySelector('[data-note-retry]');
    retry.hidden = true;
    content.textContent = '正在读取上次备注…';
    try {
      const data = await requestJSON(`/api/tasks/${region.dataset.previousNote}/previous-note`, {
        method:'POST', headers:{'X-Requested-With':'learning-practice'},
      });
      content.textContent = data.note || '上次未填写备注。';
      region.querySelector('[data-note-exposure]').hidden = !data.exposed;
      region.dataset.loaded = 'true';
    } catch (error) {
      content.textContent = `上次备注未读取：${error.message}`;
      retry.hidden = false;
    } finally { region.dataset.loading = 'false'; }
  }
  const observer = typeof IntersectionObserver === 'function' ? new IntersectionObserver(entries => {
    entries.filter(entry => entry.isIntersecting).forEach(entry => {
      if (disclosed(entry.target)) {
        observer.unobserve(entry.target);
        read(entry.target);
      }
    });
  }) : null;
  function bind() {
    document.querySelectorAll('[data-previous-note]').forEach(region => {
      if (region.dataset.bound !== 'true') {
        region.dataset.bound = 'true';
        region.querySelector('[data-note-retry]').onclick = () => read(region);
      }
      if (disclosed(region)) {
        if (observer) observer.observe(region);
        else if (region.getClientRects().length) read(region);
      }
    });
  }
  window.learningPreviousNotes = {bind};
  document.addEventListener('toggle', bind, true);
  bind();
})();
