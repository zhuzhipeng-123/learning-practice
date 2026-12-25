(() => {
  const answerLabels = {answered:'已答', unanswered:'未答', unable:'暂时不会'};
  const samePart = (left, right) => left.state === right.state && left.answer_text === right.answer_text;
  const sameProgress = (left, right) => left.note === right.note
    && left.answers.every((part, index) => samePart(part, right.answers[index]));

  function rebaseProgress(draft, remote) {
    return {
      answers: remote.answers.map((part, index) => samePart(draft.working.answers[index], draft.base.answers[index])
        ? part : draft.working.answers[index]),
      note: draft.working.note === draft.base.note ? remote.note : draft.working.note
    };
  }

  function savedText(data) {
    const labels = {aligned:'符合要点', needs_review:'需要复习', unable_to_assess:'无法评价'};
    const feedback = new Map(data.part_feedback.map(part => [part.part_key, part]));
    return [
      data.scope_note,
      data.shared_context && `共享背景\n${data.shared_context}`,
      ...data.parts.map((part, index) => {
        const evaluation = feedback.get(part.part_key);
        return [`小问 ${index + 1} · ${part.question}`,
          part.state === 'answered' ? part.answer_text : answerLabels[part.state],
          evaluation && `反馈 · ${labels[evaluation.verdict]}\n${evaluation.feedback}`].filter(Boolean).join('\n');
      })
    ].filter(Boolean).join('\n\n');
  }

  window.theoryPracticeSavedText = savedText;
  window.bindTheoryPractice = function(root, {taskId, legacyDraft, onOriginal, afterSubmission}) {
    const element = id => root.querySelector('#theory-' + id);
    const waiting = element('waiting'), editor = element('editor'), recovery = element('recovery');
    const original = element('original-start'), checkButton = element('check'), retry = element('generation-retry');
    const recoverButton = element('recover-request'), reloadButton = element('reload-progress');
    const conflict = element('conflict'), retained = element('retained'), completedLink = element('view-completed');
    const answer = element('answer'), note = element('note'), mastery = element('mastery');
    const designId = root.dataset.designId;
    let whole;
    const path = `/api/tasks/${taskId}/theory-design`;
    const store = tabLearningStore;
    const suffix = `${taskId}:${designId}`;
    const draftKey = 'learning-theory-draft-' + suffix;
    const writeKey = 'learning-theory-write-' + suffix;
    const startKey = 'learning-theory-start-' + suffix;
    const retryKey = 'learning-theory-generation-' + suffix;
    const pendingWrite = () => store.get(writeKey);
    const send = (target, values) => requestJSON(target, {
      method:'POST', headers:{'Content-Type':'application/json','X-Requested-With':'learning-practice'},
      body:JSON.stringify(values)
    });
    let mode, draft, parts, remote, currentStatus, poll, choosing, sending, composing, needsLatest, closed;
    let finishAfterComposition;
    const steps = [];
    const revealedHelp = new Map();

    function announce(message) {
      recovery.hidden = false;
      element('save-status').textContent = message;
    }

    function persist() {
      store.set(draftKey, draft);
    }

    function writeControls() {
      const pending = pendingWrite();
      recoverButton.hidden = !pending;
      recoverButton.disabled = !!sending;
      recoverButton.textContent = pending?.path.endsWith('/submit') ? '恢复上次整题提交' : '恢复上次进度保存';
      if (editor) {
        for (const button of [element('save'), element('submit')])
          button.disabled = !!(composing || sending || pending || needsLatest || closed);
      }
      reloadButton.hidden = !needsLatest || closed || !!pending;
      conflict.hidden = !remote;
      completedLink.hidden = !closed;
    }

    function showRetained() {
      const saved = store.get(draftKey);
      if (!saved?.working || !saved?.base) return;
      const items = saved.working.answers.flatMap((part, index) => samePart(part, saved.base.answers[index]) ? [] : [
        `小问 ${index + 1}\n${part.answer_text || answerLabels[part.state]}`
      ]);
      if (saved.working.note !== saved.base.note) items.push(`备注\n${saved.working.note}`);
      if (saved.mastery) items.push(`掌握程度\n${{unknown:'不会',partial:'还不熟练',proficient:'熟练'}[saved.mastery]}`);
      if (!items.length) return;
      recovery.hidden = false;
      retained.hidden = false;
      retained.querySelector('pre').textContent = items.join('\n\n');
    }

    function legacyCopy() {
      if (!legacyDraft) return;
      const text = [legacyDraft.answer, legacyDraft.note].filter(Boolean).join('\n\n');
      if (!text) return;
      const block = document.createElement('details');
      block.className = 'practice-options';
      const title = document.createElement('summary'), body = document.createElement('pre');
      title.textContent = '原题的本地草稿';
      body.className = 'theory-text';
      body.textContent = text;
      block.append(title, body);
      root.append(block);
    }

    function drawHelp() {
      const output = element('help-text');
      const help = revealedHelp.get(parts[draft.index].key);
      output.hidden = !help;
      output.textContent = help || '';
    }

    function drawProgress() {
      const {answers} = draft.working;
      const blank = answers.filter(part => part.state === 'unanswered' && !part.answer_text).length;
      steps.forEach((button, index) => {
        if (index === draft.index) button.setAttribute('aria-current', 'step');
        else button.removeAttribute('aria-current');
        button.lastElementChild.textContent = answerLabels[answers[index].state];
      });
      const selected = answers[draft.index];
      const unavailable = selected.state === 'unable';
      const unable = element('unable');
      unable.setAttribute('aria-pressed', String(unavailable));
      unable.textContent = unavailable ? '撤销暂时不会' : '这小问暂时不会';
      answer.readOnly = unavailable;
      mastery.querySelector('[value="proficient"]').disabled = !whole || answers.some(part => part.state !== 'answered');
      const empty = element('mark-empty');
      empty.hidden = blank < 2;
      empty.textContent = `将 ${blank} 个空白小问标为暂时不会`;
    }

    function drawPart(focus=false) {
      const index = draft.index;
      element('question').textContent = parts[index].question;
      answer.value = draft.working.answers[index].answer_text;
      element('previous').disabled = index === 0;
      element('next').disabled = index === parts.length - 1;
      drawProgress();
      drawHelp();
      if (focus) answer.focus();
    }

    function selectPart(index, focus=true) {
      if (composing || index < 0 || index >= parts.length) return;
      draft.index = index;
      persist();
      drawPart(focus);
    }

    function edited() {
      persist();
      drawProgress();
      if (!needsLatest && !pendingWrite() && !sending) announce(store.available
        ? '改动暂存于本标签页。保存进度后可在其他页面继续。'
        : '浏览器存储不可用。请在离开本页前保存进度。');
    }

    function compareRemote(latest) {
      if (pendingWrite()) return;
      const matches = sameProgress(draft.working, latest);
      if (!composing && (matches || sameProgress(draft.working, draft.base))) {
        draft.base = latest;
        draft.working = {answers:latest.answers.map(part => ({...part})), note:latest.note};
        note.value = draft.working.note;
        persist();
        drawPart();
      } else if (latest.revision !== draft.base.revision) {
        remote = latest;
        needsLatest = true;
        conflict.querySelector('pre').textContent = [...latest.answers.map((part, index) =>
          `小问 ${index + 1} · ${part.answer_text || answerLabels[part.state]}`),
          latest.note && `备注 · ${latest.note}`].filter(Boolean).join('\n\n');
        announce('其他页面已保存新进度。本页输入仍保留，请对照后确认使用最新版本。');
      }
    }

    async function readLatest() {
      try {
        const latest = await requestJSON(path + '/draft');
        compareRemote(latest);
        if (!remote) {
          needsLatest = false;
          announce(sameProgress(draft.working, draft.base) ? '已读取服务端进度。' :
            '已读取服务端进度，本页后续输入尚未保存。');
        }
      } catch {
        try {
          const state = await requestJSON(path);
          closed = ['completed','cancelled'].includes(state.task_status);
        } catch { /* Keep the local draft through a failed status read. */ }
        if (closed) showRetained();
        announce(closed ? '本次已结束。本标签页的新输入仍保留。' : '未能读取最新进度，本页输入仍保留。');
      }
      writeControls();
    }

    function useLatest() {
      if (!remote || composing || pendingWrite() || sending) return;
      draft.working = rebaseProgress(draft, remote);
      draft.base = remote;
      remote = null;
      needsLatest = false;
      note.value = draft.working.note;
      persist();
      drawPart();
      writeControls();
      announce('已使用最新版本，本页改动仍在。请确认后保存。');
    }

    function mount(state, initial) {
      parts = state.public.parts;
      whole = state.coverage_status === 'full';
      const restored = store.get(draftKey);
      const matchesParts = value => Array.isArray(value?.answers) && value.answers.length === parts.length
        && value.answers.every((part, index) => part?.part_key === parts[index].key);
      draft = matchesParts(restored?.working) && matchesParts(restored?.base) ? restored : {
        base:initial, working:{answers:initial.answers.map(part => ({...part})), note:initial.note},
        index:0, mastery:''
      };
      draft.index = Math.min(Math.max(draft.index || 0, 0), parts.length - 1);
      note.value = draft.working.note;
      mastery.value = draft.mastery;
      const background = element('background'), scope = element('scope');
      background.hidden = !state.public.shared_context;
      background.querySelector('p').textContent = state.public.shared_context;
      scope.hidden = !state.public.scope_note && whole;
      scope.textContent = state.public.scope_note || '本次练习只覆盖原题的一部分。';
      const nav = element('steps');
      parts.forEach((_, index) => {
        const button = document.createElement('button'), caption = document.createElement('span');
        button.type = 'button';
        caption.textContent = `小问 ${index + 1}`;
        button.append(caption, document.createElement('small'));
        button.addEventListener('click', () => selectPart(index));
        steps.push(button);
        nav.append(button);
      });
      waiting.hidden = true;
      editor.hidden = false;
      const originalQuestion = document.querySelector('#theory-original');
      if (originalQuestion) {
        originalQuestion.classList.add('theory-original-guided');
        element('original-slot').append(originalQuestion);
      }
      const topicQuestion = document.querySelector('#theory-topic-question');
      if (topicQuestion) topicQuestion.hidden = true;
      const source = document.querySelector('.practice-sheet > .source-context');
      if (source) source.open = false;
      mode = 'guided';
      drawPart();
      announce(pendingWrite() ? '上次保存未确认。恢复将使用当时的内容，本页新输入仍会保留。' :
        sameProgress(draft.working, draft.base) ? '可先保存进度，完成所有小问后再提交整题。' : '已找回本标签页输入。');
      compareRemote(initial);
      writeControls();
      legacyCopy();
    }

    async function save(pending, final=false) {
      if (sending || composing || (pendingWrite() && !pending)) return;
      if (!pending && (needsLatest || closed)) return;
      let values = pending?.values;
      if (!pending) {
        const {answers, note: noteText} = draft.working;
        const blankText = answers.findIndex(part => part.state === 'unanswered' && part.answer_text);
        if (blankText >= 0) {
          selectPart(blankText);
          announce('这小问只有空白字符。请填写回答、清空或标记暂时不会。');
          return;
        }
        const unfinished = answers.findIndex(part => part.state === 'unanswered');
        if (final && unfinished >= 0) {
          selectPart(unfinished);
          announce('请完成每个小问，或明确标记暂时不会。进度仍可单独保存。');
          return;
        }
        values = {design_id:designId, expected_revision:draft.base.revision, answers:answers.map(part => ({...part})), note:noteText};
        if (final) {
          const allUnable = answers.every(part => part.state === 'unable');
          if (mastery.value === 'proficient' && (!whole || answers.some(part => part.state !== 'answered'))) {
            announce('覆盖整题且每个小问都已回答时可以选择熟练。');
            mastery.focus();
            return;
          }
          if (allUnable && !mastery.value) {
            announce('整题明确不会时，请选择当前掌握程度。');
            mastery.focus();
            return;
          }
          if (mastery.value) values.mastery_level = mastery.value;
          const basis = allUnable && whole && document.querySelector('#review-basis-choice');
          if (basis) {
            const choice = basis.querySelector('input:checked');
            if (!choice) {
              announce('请先选择保留已有复习版本或改用本次题目版本。');
              basis.querySelector('input')?.focus();
              return;
            }
            values.review_choice = choice.value;
            values.expected_review_round_id = basis.dataset.reviewRoundId;
          }
        }
      }
      const target = pending?.path || path + (final ? '/submit' : '/draft');
      final = target.endsWith('/submit');
      sending = true;
      writeControls();
      announce(final ? '正在确认整题提交…' : '正在保存进度…');
      try {
        const accepted = await savedRequest(writeKey, target, values, final ? 'POST' : 'PUT', store);
        if (!draft) draft = store.get(draftKey);
        if (draft) {
          draft.base = {revision:accepted.revision, answers:values.answers, note:values.note};
          if (final && draft.mastery === (values.mastery_level || '')) draft.mastery = '';
          if (final && !composing && sameProgress(draft.working, draft.base) && !draft.mastery) store.remove(draftKey);
          else persist();
        }
        if (final) {
          closed = true;
          if (composing) {
            finishAfterComposition = true;
            announce('整题已保存，输入结束后将保留新文字并显示提交结果。');
          } else afterSubmission();
          return;
        }
        remote = null;
        needsLatest = false;
        announce(!draft || sameProgress(draft.working, draft.base) ? '进度已保存，整题尚未提交。' :
          '原进度已保存。本页后续输入尚未保存。');
        if (pending && editor) await readLatest();
      } catch (error) {
        if (error.pending) announce('保存结果未确认，请恢复上次保存。本页新输入仍保留。');
        else if (error.status === 409 && /进度|未提交的分题作答/.test(error.message)) {
          needsLatest = true;
          await readLatest();
        } else announce(`没有保存。 ${error.message}`);
      } finally {
        sending = false;
        writeControls();
      }
    }

    function waitMessage(message) {
      element('design-status').textContent = message;
    }

    async function choose(presentation, state, frozen=store.get(startKey)) {
      if (mode || choosing) return;
      const values = frozen || {entry_mode:'web', started_at:new Date().toISOString(), presentation, design_id:designId,
        ...(presentation === 'guided' ? {output_hash:state.output_hash} : {})};
      clearTimeout(poll);
      choosing = true;
      store.set(startKey, values);
      original.hidden = true;
      checkButton.hidden = true;
      retry.hidden = true;
      waitMessage('正在确认本次问法…');
      let conflictState;
      try {
        await send(`/api/tasks/${taskId}/attempts`, values);
        if (values.presentation === 'guided') {
          if (!state?.public) state = await requestJSON(path);
          const initial = await requestJSON(path + '/draft');
          mount(state, initial);
        } else {
          mode = 'original';
          root.hidden = true;
          document.querySelector('#original-composer').hidden = false;
          onOriginal();
        }
        store.remove(startKey);
      } catch (error) {
        if (error.definitelyRejected) store.remove(startKey);
        if (error.status === 409) {
          try { conflictState = await requestJSON(path); } catch { /* Retry reads the authoritative binding. */ }
        }
        waitMessage(error.definitelyRejected ? error.message : '问法选择未确认，可恢复上次选择。');
        checkButton.hidden = false;
        checkButton.textContent = store.get(startKey) ? '恢复上次选择' : '重新读取';
        original.hidden = !!store.get(startKey);
      } finally {
        choosing = false;
      }
      if (['completed','cancelled'].includes(conflictState?.task_status)) {
        markClosed();
      } else if (conflictState?.presentation && conflictState.presentation !== values.presentation) {
        await choose(conflictState.presentation, conflictState, null);
      }
    }

    function markClosed() {
      closed = true;
      waiting.hidden = true;
      announce('本次练习已结束。本标签页输入仍可找回。');
      showRetained();
      writeControls();
    }

    function showWaitingStatus(state) {
      const queued = state.status === 'queued' && !state.error_code;
      const working = state.status === 'running' || queued;
      waitMessage(state.retry_at ? '模型暂时限流，稍后可重试；现在也可以按原题作答。' :
        queued ? '正在排队整理。现在也可以按原题作答。' :
          working ? '正在整理问法。现在也可以按原题作答。' :
            state.error_message || '题目整理尚未完成，可重试或按原题作答。');
      retry.hidden = (working || !state.can_retry) && !store.get(retryKey);
      retry.textContent = store.get(retryKey) ? '恢复上次整理请求' : '重试题目整理';
      original.hidden = false;
      checkButton.hidden = working;
      if (working) poll = setTimeout(readStatus, Math.min(state.wait_ms ?? 1800, 1800));
    }

    async function readStatus() {
      if (mode || choosing || closed) return;
      clearTimeout(poll);
      try {
        const state = await requestJSON(path);
        if (mode || choosing || closed) return;
        currentStatus = state;
        if (['completed','cancelled'].includes(state.task_status)) return markClosed();
        const frozen = store.get(startKey);
        if (frozen) return await choose(frozen.presentation, state, frozen);
        if (state.public || state.presentation === 'guided') return await choose('guided', state);
        if (legacyDraft || state.presentation === 'original' || !state.available || ['original','skipped','insufficient'].includes(state.status)) {
          return await choose('original', state);
        }
        showWaitingStatus(state);
      } catch {
        waitMessage('暂时读不到整理状态，可重新读取。');
        checkButton.hidden = false;
        original.hidden = !!store.get(startKey);
      }
    }

    recoverButton.addEventListener('click', () => {
      const pending = pendingWrite();
      if (pending) save(pending);
    });
    reloadButton.addEventListener('click', readLatest);
    element('rebase').addEventListener('click', useLatest);
    if (!editor) {
      if (pendingWrite()) announce('上次保存结果未确认，可恢复原请求。');
      showRetained();
      writeControls();
      return {ensure() {}};
    }
    original.addEventListener('click', () => choose('original', currentStatus));
    checkButton.addEventListener('click', () => {
      const frozen = store.get(startKey);
      if (frozen) choose(frozen.presentation, currentStatus, frozen);
      else readStatus();
    });
    retry.addEventListener('click', async () => {
      const unlock = lockControls([retry]);
      try {
        const prior = store.get(retryKey);
        await savedRequest(retryKey, path + '/retry', prior?.values || {expected_design_id:designId}, 'POST', store);
        await readStatus();
      } catch (error) {
        if (!mode && !choosing) {
          waitMessage(error.message);
          if (error.pending) retry.textContent = '恢复上次整理请求';
        }
      } finally { unlock(); }
    });
    function updateAnswer() {
      const part = draft.working.answers[draft.index];
      if (part.state === 'unable') return;
      part.answer_text = answer.value;
      part.state = answer.value.trim() ? 'answered' : 'unanswered';
      edited();
    }
    answer.addEventListener('input', updateAnswer);
    note.addEventListener('input', () => { draft.working.note = note.value; edited(); });
    for (const input of [answer, note]) {
      input.addEventListener('compositionstart', () => { composing = true; writeControls(); });
      input.addEventListener('compositionend', () => {
        composing = false;
        if (input === answer) updateAnswer();
        else { draft.working.note = note.value; edited(); }
        writeControls();
        if (finishAfterComposition) afterSubmission();
      });
    }
    mastery.addEventListener('change', () => { draft.mastery = mastery.value; persist(); });
    element('unable').addEventListener('click', () => {
      if (composing) return;
      const part = draft.working.answers[draft.index];
      if (part.answer_text) {
        announce('本问已有文字。清空输入后可标记暂时不会。');
        return;
      }
      part.state = part.state === 'unable' ? 'unanswered' : 'unable';
      edited();
    });
    element('mark-empty').addEventListener('click', () => {
      if (composing) return;
      for (const part of draft.working.answers)
        if (part.state === 'unanswered' && !part.answer_text) part.state = 'unable';
      edited();
    });
    element('previous').addEventListener('click', () => selectPart(draft.index - 1));
    element('next').addEventListener('click', () => selectPart(draft.index + 1));
    element('save').addEventListener('click', () => save(null));
    element('submit').addEventListener('click', () => save(null, true));
    for (const button of root.querySelectorAll('[data-theory-help]')) {
      button.addEventListener('click', async () => {
        const key = parts[draft.index].key, unlock = lockControls([button]);
        try {
          const value = await send(path + '/help', {design_id:designId, part_key:key, kind:button.dataset.theoryHelp});
          const label = {clarification:'题意澄清', hint:'提示', explanation:'AI 讲解'}[value.kind];
          revealedHelp.set(key, `${label}\n${value.text}${value.answer_exposed ?
            '\n已记录本题曝光，本次作答不计独立通过。' : ''}`);
          drawHelp();
        } catch (error) { announce(error.message); }
        finally { unlock(); }
      });
    }
    const frozen = store.get(startKey);
    if (frozen) choose(frozen.presentation, null, frozen);
    else if (legacyDraft) choose('original', null);
    else readStatus();
    return {ensure() {
      if (!mode) throw new Error('请先确认本次作答方式，再查看参考。');
    }};
  };

  if (typeof module !== 'undefined') module.exports = {sameProgress, rebaseProgress, savedText};
})();
