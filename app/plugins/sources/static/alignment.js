(() => {
  const buttons = [...document.querySelectorAll('[data-align-source]')];
  const output = document.querySelector('#alignment-result');
  if (!output) return;
  const labels = {excluded:'不符合标题规则，停止新抽题（历史保留）',added:'新增题目',updated:'修改题目',removed:'确认移除（历史保留）',missing:'原位置缺失，暂停新抽题待核验',restored:'恢复题目',modules_added:'新增目录 / 标题',modules_removed:'移除目录 / 标题',modules_updated:'调整目录 / 标题'};
  const decisions = {single:'单题 / 多种解法',split:'建议拆题',note:'知识笔记',missing:'资料不足'};
  let timer, watching = false, polling = false, repoll = false, sources = [];
  const submitting = new Set();
  const requestSlot = id => `learning-alignment-${id || 'all'}`;
  const pendingFor = id => learningStore.get(requestSlot(id));
  const noteInput = document.querySelector('#alignment-note');
  const noteDraft = bindDraft(noteInput, 'learning-alignment-note', tabLearningStore);
  const originalLabels = new Map(buttons.map(button => [button, button.textContent]));
  function updateButtons() {
    buttons.forEach(button => {
      const id = button.dataset.alignSource;
      button.textContent = pendingFor(id) ? '恢复上次对齐请求' : originalLabels.get(button);
      const related = source => !id || (source.member_source_ids || [source.id]).includes(id);
      button.disabled = submitting.has('') || submitting.has(id) || (!id && submitting.size > 0)
        || sources.some(source => related(source) && (source.running || (source.member_source_ids || [source.id]).some(member => submitting.has(member))));
    });
  }
  function line(parent, tag, value) { const node=document.createElement(tag);node.textContent=value;parent.append(node);return node; }
  function render(sources) {
    output.hidden=false;output.replaceChildren();
    for (const source of sources) {
      const box=document.createElement('article');output.append(box);
      let summary = {};
      try { summary=JSON.parse(source.summary_json || '{}') || {}; }
      catch { line(box,'p','这份历史报告暂时无法解析，可重新对齐；其他来源仍可操作。'); }
      if (summary.change_note) line(box,'p',`你的改动说明：${summary.change_note}`);
      if (summary.user_review) {line(box,'p',`模型复核：${summary.user_review.review}`); for (const item of summary.user_review.unresolved || []) line(box,'p',`待核验：${item}`);}
      if (summary.review_error) line(box,'p',`原文对齐已保留，模型复核未完成：${summary.review_error}`);
      const failureLabels={discovery:'目录读取失败',documents:'文档处理失败',aggregation:'结果汇总失败',review:'改动复核失败',finalization:'结果保存失败'};
      const failedLabel=failureLabels[summary.failure_stage] || '对齐失败';
      line(box,'h4',`${source.question_type==='theory'?'八股':'代码'} · ${source.running ? '正在对齐…' : source.sync_status==='failed' ? failedLabel : '最近一次对齐结果'}`);
      if (source.last_check_at) line(box,'p',`检查时间：${new Date(source.last_check_at).toLocaleString()}`);
      if (source.last_error && !summary.documents?.length) line(box,'p',source.last_error);
      if (summary.phase) {
        line(box,'p',`目录遍历：${summary.tree_complete ? '已完整读取可访问的目录树' : '尚未完成 / 有缺项'}；发现 ${summary.discovered_nodes || 0} 个节点。`);
        for (const error of summary.tree_errors || []) line(box,'p',`${error.path}：${error.error}`);
        for (const error of summary.stage_errors || []) line(box,'p',`${failureLabels[error.stage] || '对齐失败'}：${error.error}`);
        const docs=summary.documents || [];
        line(box,'p',`文档进度：${docs.filter(item=>['complete','partial','failed'].includes(item.status)).length} / ${docs.length}。${summary.phase==='discovery' ? '正在递归查找所有子目录…' : ''}`);
        const dc=summary.document_changes || {};
        for (const [key,label] of Object.entries({added:'发现 / 新增文档节点',moved:'移动 / 改名文档节点',missing:'缺失文档节点',restored:'恢复文档节点',unsupported:'未支持的文档类型'})) {
          if (!dc[key]?.length) continue;
          const detail=line(box,'details','');line(detail,'summary',`${label}（${dc[key].length}）`);
          for (const item of dc[key]) line(detail,'p',typeof item==='string' ? item : item.before ? `${item.before} → ${item.after}` : `${item.path}：${item.error || (item.confirmed ? '已确认移除，历史保留' : '首次缺失，暂停新抽题')}`);
        }
        if (docs.length) {
          const detail=line(box,'details','');line(detail,'summary','逐篇文档读取结果');
          const states={pending:'等待中',reading:'读取正文和素材',analyzing:'大模型分析中',complete:'已完成',partial:'有待确认项',failed:'失败'};
          for (const item of docs) {
            line(detail,'p',`${item.path}：${states[item.status]}${item.result ? ` · ${item.result.block_count || 0} 个原文块 · ${item.result.published_count || 0} 道已入库 · ${item.result.candidate_count || 0} 条待确认 · ${item.result.unsupported_block_count || 0} 个未支持内容块 · ${item.result.material_failures || 0} 个素材失败` : ''}${item.error ? ' — '+item.error : ''}`);
            for (const error of item.result?.material_errors || []) line(detail,'p',typeof error==='string' ? error : JSON.stringify(error));
          }
        }
      }
      if (source.running) line(box,'p',summary.analysis?.status==='running' ? `大模型分析中：${summary.analysis.processed} / ${summary.analysis.total} 条` : '正在检查文档版本、题目边界和图片 / 表格，请稍候。');
      const changes=summary.changes;
      if (changes) {
        line(box,'p',`新增 ${changes.added?.length || 0} · 修改 ${changes.updated?.length || 0} · 确认移除 ${changes.removed?.length || 0} · 缺失待核验 ${changes.missing?.length || 0} · 未变化 ${changes.unchanged || 0}`);
        for (const [key,label] of Object.entries(labels)) {
          if (!changes[key]?.length) continue;
          const details=line(box,'details','');line(details,'summary',`${label}（${changes[key].length}）`);
          const list=line(details,'ul','');
          for (const item of changes[key]) line(list,'li',typeof item==='string' ? item : item.before ? `${item.before} → ${item.after}` : `${item.title} · ${item.module}${item.changed_fields ? "："+item.changed_fields.join("、") : ""}${item.previous_module && item.previous_module!==item.module ? `（原：${item.previous_module}）`:''}`);
        }
      }
      if (summary.candidate_count) line(box,'p',`待确认候选 ${summary.candidate_count} 条；需在题库管理中确认后进入抽题。`);
      const analysis=summary.analysis;
      if (analysis) {
        line(box,'p',analysis.status==='not_needed' ? '没有需要模型判断的候选。' : `大模型已分析 ${analysis.processed || 0} / ${analysis.total || 0} 条${analysis.errors?.length ? '，未全部完成' : ''}。`);
        for (const error of analysis.errors || []) line(box,'p',`分析失败：${error}。可修复配置后再次点击对齐。`);
        if (analysis.suggestions?.length) {
          const details=line(box,'details','');line(details,'summary','查看大模型的逐条分析');
          for (const item of analysis.suggestions) line(details,'p',`${item.title}：${decisions[item.decision]}。${item.reason}${item.parts?.length ? '；建议：'+item.parts.join(' / ') : ''}`);
        }
      }
    }
  }
  async function poll() {
    if (polling) { repoll = true; return; }
    polling = true; clearTimeout(timer);
    try {
      const data=await requestJSON('/api/source-status');
      sources = data.sources; updateButtons();
      let running=data.sources.some(source=>source.running), recoverable=false, unknown=false;
      for (const button of buttons) {
        const pending=pendingFor(button.dataset.alignSource);
        if (!pending) continue;
        try {
          const state=await requestJSON(`/api/alignment-requests/${encodeURIComponent(pending.key)}`);
          if (state.terminal) {
            if (pendingFor(button.dataset.alignSource)?.key===pending.key) {
              learningStore.remove(requestSlot(button.dataset.alignSource));
              noteDraft.clear(pending.values.change_note);
            }
          } else if (state.status==='recoverable') recoverable=true;
          else running=true;
        } catch(error) {
          if (error.status===404) unknown=true;
          else line(output,'p',`恢复对齐状态失败：${error.message}`);
        }
      }
      updateButtons();
      if (watching || running || recoverable || unknown) render(data.sources);
      for (const button of buttons) {
        const pending=pendingFor(button.dataset.alignSource);
        if (pending) line(output,'p',`${button.dataset.alignSource ? '这个来源' : '全部来源'}的原请求说明：${pending.values.change_note || '（无）'}。恢复按钮会使用原说明；当前输入可继续作为新草稿。`);
      }
      if (running) { watching=true;timer=setTimeout(poll,2000); }
      else if (recoverable) {
        watching=false;
        line(output,'p','服务曾中断，这轮对齐已保留。点击原按钮可按同一请求继续，不会新建一轮。');
      }
      else if (unknown) {
        watching=false;
        line(output,'p','服务尚未找到这次请求。点击恢复按钮可用原请求标识继续。');
      }
      else if (watching) {
        watching=false;
        line(output,'p','本轮对齐已结束。历史任务、作答和评价保持原样。');
        const link=line(output,'a','刷新页面，查看最新模块和候选 →');link.href=location.pathname;
      }
    } catch(error) {
      output.hidden=false;line(output,'p',`${error.message} 页面将在 5 秒后重新查询后台状态。`);
      timer=setTimeout(poll,5000);
    } finally { polling = false; if (repoll) { repoll = false; clearTimeout(timer); timer = setTimeout(poll, 0); } }
  }
  buttons.forEach(button=>button.addEventListener('click',async()=>{
    const id=button.dataset.alignSource, path=id ? `/api/sources/${id}/sync` : '/api/sources/align-all';
    let pending=pendingFor(id);
    if (pending && pending.path!==path) {output.hidden=false;line(output,'p','来源路径已变化，请检查上次对齐请求。');return;}
    if (!pending) {
      pending={key:crypto.randomUUID(),path,method:'POST',values:{change_note:noteInput?.value || ''}};
      learningStore.set(requestSlot(id),pending);
    }
    submitting.add(id); updateButtons(); output.hidden=false;
    line(output,'p','已请求重新对齐：本次会读取最新内容，并分析待确认的题目边界…');
    try {
      clearTimeout(timer);
      await requestJSON(pending.path,{method:pending.method || 'POST',headers:{'X-Requested-With':'learning-practice','Content-Type':'application/json','Idempotency-Key':pending.key},body:JSON.stringify(pending.values)});
      watching=true;await poll();
    } catch(error) {
      if (error.definitelyRejected && pendingFor(id)?.key===pending.key) learningStore.remove(requestSlot(id));
      line(output,'p',error.message);
      if (!error.definitelyRejected) {watching=true;await poll();}
    }
    finally { submitting.delete(id); updateButtons(); }
  }));
  const history=document.querySelector('#show-alignment-result');
  history?.addEventListener('click',async()=>{try {render((await requestJSON('/api/source-status')).sources);}catch(error){output.hidden=false;output.textContent=error.message;}});
  if (buttons.some(button=>pendingFor(button.dataset.alignSource))) {
    watching=true;
    const section=output.closest?.('details');
    if (section) section.open=true;
  }
  updateButtons();
  poll();
})();
