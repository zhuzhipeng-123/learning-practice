function reviewPracticeLink(path, anchor = location.hash) {
  if (location.pathname !== '/review') return path;
  const back = new URL(location.href);
  back.searchParams.delete('saved_task');
  back.hash = anchor;
  const target = new URL(path, location.origin);
  target.searchParams.set('return_to', back.pathname + back.search + back.hash);
  return target.pathname + target.search;
}

for (const link of document.querySelectorAll('[data-continue-review]')) {
  link.href = reviewPracticeLink(link.getAttribute('href'), '#' + link.closest('.review-item').id);
}
const savedReviewLink = document.querySelector('[data-review-saved-link]');
if (savedReviewLink) {
  savedReviewLink.href = reviewPracticeLink(savedReviewLink.getAttribute('href'));
  const row = document.getElementById(location.hash.slice(1));
  const notice = document.querySelector('#review-saved');
  if (row?.matches('.review-item') && !row.closest('details:not([open])')) row.before(notice);
  else document.getElementById('review-' + notice.dataset.savedKind)?.prepend(notice);
  requestAnimationFrame(() => notice.scrollIntoView({block:'center'}));
}

for (const button of document.querySelectorAll('[data-review-question]')) {
  button.addEventListener('click', async () => {
    button.disabled = true;
    const output = button.closest('[data-review-kind]')?.querySelector('[role="status"]') || document.querySelector('#review-result');
    try {
      const data = await savedRequest(`learning-review-${button.dataset.reviewQuestion}`, `/api/questions/${button.dataset.reviewQuestion}/start-review`, {});
      const row = button.closest('.review-item');
      const path = reviewPracticeLink(`/practice/${data.task_id}`, row ? '#' + row.id : '');
      if (data.version_conflict) {
        output.textContent = data.message;
        const link = document.createElement('a'); link.href = path; link.textContent = '继续已安排的版本 →'; output.append(link);
      } else location.href = path;
    } catch (error) { output.textContent = error.message; }
    finally { button.disabled = false; }
  });
}

function loadReviewMaterial(target) {
  const question = target.dataset.materialQuestion, version = target.dataset.materialVersion;
  const fallback = target.textContent;
  const load = () => requestJSON(`/api/questions/${question}/versions/${version}/prompt-materials`)
    .then(data => learningMaterials.render(target, data.materials,
      blockId => `/api/questions/${question}/versions/${version}/materials/${encodeURIComponent(blockId)}`,
      fallback))
    .catch(() => learningMaterials.showLoadFailure(target, load));
  load();
}

const materialTargets = document.querySelectorAll('[data-material-version]');
if ('IntersectionObserver' in window) {
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      observer.unobserve(entry.target);
      loadReviewMaterial(entry.target);
    }
  }, {rootMargin:'600px 0px'});
  for (const target of materialTargets) observer.observe(target);
} else {
  for (const target of materialTargets) loadReviewMaterial(target);
}
