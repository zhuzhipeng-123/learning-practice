function readSearchNote(item) {
  const query = new URLSearchParams({attempt_id:item.dataset.recordAttempt, note_only:'true'});
  return requestJSON('/api/tasks/' + encodeURIComponent(item.dataset.recordTask) +
    '/saved-answer?' + query, {method:'POST',headers:{'X-Requested-With':'learning-practice'}});
}

const noteViews = document.querySelectorAll('[data-record-note]');
const noteObserver = 'IntersectionObserver' in window ? new IntersectionObserver(entries => {
  for (const {target, isIntersecting} of entries) {
    if (!isIntersecting) continue;
    noteObserver.unobserve(target);
    loadSearchNote(target);
  }
}) : null;

async function loadSearchNote(view) {
  const status = view.querySelector('[data-note-status]');
  const body = view.querySelector('[data-note-body]');
  const retry = view.querySelector('[data-note-retry]');
  retry.hidden = true;
  status.textContent = '正在加载我的备注…';
  try {
    const data = await readSearchNote(view.closest('.search-result'));
    body.textContent = '我的备注：' + data.note;
    body.hidden = false;
    status.hidden = true;
  } catch (error) {
    status.textContent = '备注未能加载。' + error.message;
    retry.hidden = false;
  }
}

for (const view of noteViews) {
  view.querySelector('[data-note-retry]').onclick = () => loadSearchNote(view);
  if (noteObserver) noteObserver.observe(view);
  else loadSearchNote(view);
}
