const reevaluation = document.querySelector('#reevaluate');
if (reevaluation && learningStore.get(`learning-reevaluate-${reevaluation.dataset.attemptId}`)) {
  document.querySelector('#evaluation-options')?.setAttribute('open', '');
  document.querySelector('#reevaluation-options')?.setAttribute('open', '');
  reevaluation.textContent = '恢复上次重新评价';
  const status = document.querySelector('#reevaluation-status');
  if (status) { status.hidden = false; status.textContent = '上次请求结果未确认，将恢复原请求与设置。'; }
}

action("#run-evaluation", async button => {
  show("正在评价，回答已保存在本地……");
  await showEvaluation(await request(`/api/model-jobs/${button.dataset.jobId}/run`, {}));
});
action("#reevaluate", async button => {
  const keyName = `learning-reevaluate-${button.dataset.attemptId}`;
  let key = learningStore.get(keyName);
  if (!key) {
    key = crypto.randomUUID();
    learningStore.set(keyName, key);
  }
  const job = await request(`/api/attempts/${button.dataset.attemptId}/reevaluate`, {}, key);
  learningStore.remove(keyName);
  button.textContent = '按当前设置重新评价';
  const status = document.querySelector('#reevaluation-status');
  if (status) status.hidden = true;
  // Keep the new job reachable even when the network call fails.
  let retry = document.querySelector("#run-evaluation");
  if (!retry) {
    retry = document.createElement("button");
    retry.id = "run-evaluation";
    retry.textContent = "按本次设置重试";
    button.after(retry);
    action("#run-evaluation", async current => {
      await showEvaluation(await request(`/api/model-jobs/${current.dataset.jobId}/run`, {}));
    });
  }
  retry.dataset.jobId = job.job_id; retry.hidden = false;
  retry.disabled = true;
  show("正在用当前设置重新评价，原回答与历史评价已保留……");
  try { await showEvaluation(await request(`/api/model-jobs/${job.job_id}/run`, {})); }
  finally { retry.disabled = false; }
});

async function showEvaluation(data) {
  show(evaluationText(data));
  await refreshEvaluationState();
}
