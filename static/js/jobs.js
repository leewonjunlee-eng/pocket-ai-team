import {$,add,button,ask,date,toast} from './ui.js';
import {api,request} from './api.js';
import {reset} from './chat.js';
import {state} from './state.js';

const base = '/api/jobs', page = $('#page');
const url = job => base + '/' + encodeURIComponent(job.id);
function edit(job) {
  const view = reset(null,job ? '예약 작업 수정' : '새 예약 작업');
  const form = add(page,'form','panel editor');
  const fields = {};
  for (const [key,label,hint] of [['name','이름',''],['prompt','프롬프트',''],['schedule','일정','0 9 * * * 또는 every 2h']]) {
    const field = fields[key] = add(add(form,'label','',label),key === 'prompt' ? 'textarea' : 'input');
    field.value = job?.[key] ?? (key === 'schedule' ? job?.schedule_display : '') ?? '';
    field.placeholder = hint;
    field.required = true;
  }
  const error = add(form,'div','error');
  error.setAttribute('role','alert');
  const footer = add(form,'footer');
  button(footer,'취소',jobs);
  const save = add(footer,'button','primary','저장');
  fields.name.focus();
  form.noValidate = true;
  form.onsubmit = async e => {
    e.preventDefault();
    error.textContent = '';
    const body = {};
    for (const [key,field] of Object.entries(fields)) {
      if (!field.value.trim()) {
        error.textContent = '모든 항목을 입력하세요.';
        field.focus();
        return;
      }
      if (!job || field.value !== (key === 'schedule' ? job.schedule_display : job[key]))
        body[key] = field.value.trim();
    }
    save.disabled = true;
    try {
      if (Object.keys(body).length) await request(job ? url(job) : base,job ? 'PATCH' : 'POST',body);
      if (view === state.view) await jobs();
    } catch (err) { error.textContent = err.message; }
    finally { save.disabled = false; }
  };
}
export async function jobs() {
  const view = reset(null,'예약 작업');
  button(page,'＋ 새 작업',() => edit(),'primary').focus();
  try {
    const data = await api(base);
    if (state.view !== view) return;
    if (!data.jobs.length) add(page,'p','note','등록된 예약 작업이 없습니다.');
    for (const job of data.jobs) {
      const card = add(page,'section','panel');
      add(card,'strong','',job.name);
      add(card,'div','note',[job.state,job.schedule_display,job.provider,job.model,...(job.skills || [])].filter(Boolean).join(' · '));
      add(card,'p','',job.prompt);
      add(card,'div','note','다음 실행 · '+date(job.next_run_at));
      add(card,'div','note','최근 실행 · '+date(job.last_run_at)+' · '+(job.last_status || '—'));
      if (job.last_error) add(card,'div','error',job.last_error);
      const actions = add(card,'footer');
      async function act(action) {
        for (const b of actions.children) b.disabled = true;
        try {
          await request(url(job)+(action ? '/'+action : ''),action ? 'POST' : 'DELETE');
          if (view === state.view) await jobs();
        } finally { for (const b of actions.children) b.disabled = false; }
      }
      button(actions,'수정',() => edit(job));
      button(actions,job.enabled ? '일시 중지' : '재개',() => act(job.enabled ? 'pause' : 'resume'));
      button(actions,'지금 실행',() => act('run'));
      button(actions,'삭제',() => ask('작업 삭제',job.name,() => act('')),'error');
    }
  } catch (err) { toast(err); }
}
