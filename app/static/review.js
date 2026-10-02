for (const button of document.querySelectorAll('[data-review-question]')) {
  button.addEventListener('click', async () => {
    button.disabled = true;
    const output = button.closest('[data-review-kind]')?.querySelector('[role="status"]') || document.querySelector('#review-result');
    try {
      const data = await savedRequest(`learning-review-${button.dataset.reviewQuestion}`, `/api/questions/${button.dataset.reviewQuestion}/start-review`, {});
      if (data.version_conflict) {
        output.textContent = data.message;
        const link = document.createElement('a'); link.href = `/practice/${data.task_id}`; link.textContent = '继续已安排的版本 →'; output.append(link);
      } else location.href = `/practice/${data.task_id}`;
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
