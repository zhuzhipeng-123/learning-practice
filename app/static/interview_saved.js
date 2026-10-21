(() => {
const root = document.querySelector('[data-session-id]');
const {showDialogue} = createInterviewEvidence(root);
const button = root.querySelector('[data-interview-action="dialogue"]');
button?.addEventListener('click', async () => {
  const status = document.querySelector('#interview-dialogue-status');
  const unlock = lockControls([button]);
  try {
    const data = await requestJSON(`/api/interviews/${root.dataset.sessionId}/dialogue`, {
      method:'POST', headers:{'X-Requested-With':'learning-practice'}
    });
    showDialogue(data); status.textContent = '完整对话已加载，已记录答案暴露。';
  } catch (error) { status.textContent = error.message; }
  finally { unlock(); }
});
})();
