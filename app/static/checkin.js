(() => {
  const reminder=document.querySelector('#checkin-reminder'), reminderStatus=document.querySelector('#reminder-status');
  const systemStatus = document.querySelector('#reminder-system-status');
  let statusRequest = 0;
  async function readReminderStatus() {
    if (!systemStatus) return;
    const sequence = ++statusRequest;
    const labels = {
      enabled:'Windows 提醒已启用', missing:'Windows 提醒未安装',
      disabled:'Windows 提醒已停用', mismatch:'Windows 提醒与保存的设置不一致',
      unsupported:'当前系统不支持 Windows 提醒', unknown:'暂时无法查询 Windows 提醒'
    };
    try {
      const data = await requestJSON('/api/checkin-reminder/status', {cache:'no-store'});
      if (sequence !== statusRequest) return;
      const next = data.next_run ? new Date(data.next_run).toLocaleString('zh-CN', {hour12:false}) : '';
      systemStatus.textContent = (labels[data.state] || labels.unknown) +
        (data.state === 'enabled' && next ? ' · 下次 ' + next : '') +
        (['missing','disabled','mismatch'].includes(data.state) ? '。可保存提醒时间重新应用。' : '。');
    } catch {
      if (sequence === statusRequest) systemStatus.textContent = labels.unknown + '。';
    }
  }
  readReminderStatus();
  reminder.onsubmit=async event=>{
    event.preventDefault();const key='learning-checkin-reminder', pending=learningStore.get(key);
    const unlock=lockControls(reminder.querySelectorAll('input,button'));
    try {
      const data=await savedRequest(key,'/api/checkin-reminder',pending?.values || {time:document.querySelector('#reminder-time').value,expected_revision:Number(reminder.dataset.revision)},'PUT');
      reminder.dataset.revision=String(data.revision);
      document.querySelector('#reminder-time').value=data.time;
      reminder.closest('details').querySelector('summary').textContent=`提醒时间 · 每天 ${data.time}`;
      readReminderStatus();
      reminderStatus.textContent=data.scheduled?'提醒时间已更新。':'时间已保存，但Windows提醒未能更新，请再次保存重试。';
    } catch(error){reminderStatus.textContent=error.message;}
    finally {unlock();}
  };
  const form=document.querySelector('#checkin'), status=document.querySelector('#checkin-status');
  const scores = Object.fromEntries(Array.from(form.querySelectorAll('[data-score]'),
    input => [input.name, input]));
  const fields = Object.keys(scores);
  const key=`learning-checkin-${form.dataset.day}`, draftKey=`${key}-draft`;
  const read=()=>Object.fromEntries([...fields.map(k=>[k,scores[k].value]),['note',document.querySelector('#checkin-note').value]]);
  const draft=learningStore.get(draftKey);
  if(draft) {
    if(draft.base_revision !== undefined) form.dataset.revision=String(draft.base_revision);
    for(const k of fields) scores[k].value=draft[k];
    document.querySelector('#checkin-note').value=draft.note;
    status.textContent='已恢复未保存的输入。';
  }
  form.addEventListener('input',()=>learningStore.set(draftKey,{...read(),base_revision:Number(form.dataset.revision)}));
  document.querySelector('#checkin-day').onchange=e=>{if(e.target.value) location.href=`/daily-checkin?day=${e.target.value}`;};
  const reload=document.querySelector('#checkin-reload');
  reload.onclick=()=>{learningStore.set(draftKey,read());location.reload();};
  if(learningStore.get(key)) status.textContent='上次保存未确认，点击保存会先恢复原请求，较新输入保留。';
  form.onsubmit=async e=>{
    e.preventDefault(); const unlock=lockControls(form.querySelectorAll('input,textarea,button'));
    const pending=learningStore.get(key), values=read();
    try {
      const body=pending?.values || {...Object.fromEntries(fields.map(k=>[k,Number(values[k])])),note:values.note,expected_revision:Number(form.dataset.revision)};
      const saved=await savedRequest(key,`/api/checkins/${form.dataset.day}`,body,'PUT');
      form.dataset.revision=String(saved.revision);
      if(fields.every(k=>String(body[k])===String(values[k])) && body.note===values.note) {
        learningStore.remove(draftKey); location.reload();
      } else {learningStore.set(draftKey,{...values,base_revision:saved.revision});status.textContent='原记录已保存；当前较新输入仍未保存，再次点击可保存。';}
    } catch(error) {status.textContent=error.definitelyRejected?`没有保存：${error.message}`:`保存未确认：${error.message}`;reload.hidden=error.status!==409;}
    finally {unlock();}
  };
})();
