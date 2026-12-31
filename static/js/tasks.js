import {$,add,button,ask,copy,copyFrom,date,toast} from './ui.js';
import {api,request} from './api.js';
import {reset} from './chat.js';
import {state} from './state.js';
import {renderMessage} from './messages.js';

const page = $('#page');
const LABELS = {triage:'분류 대기',todo:'선행 작업 대기',scheduled:'예약됨',ready:'대기',running:'진행 중',blocked:'확인 필요',review:'검토',done:'완료'};
const POLL_MS = 5000;
const url = (kind,id,action = '') => '/api/' + kind + '/' + encodeURIComponent(id) + (action && '/' + action);
const docURL = id => 'https://docs.google.com/document/d/' + encodeURIComponent(id) + '/edit';
let timer;
function poll(view, load) {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    if (view !== state.view) return;
    if (!document.hidden) await load().catch(toast);
    if (view === state.view) poll(view,load);
  },POLL_MS);
}
// Writes take seconds: only navigate if the user is still on the page they clicked from.
async function change(path, method, body, next) {
  const view = state.view;
  await request(path,method,body);
  if (view === state.view) await next();
}
function field(form, label, tag, value = '') {
  const node = add(add(form,'label','',label),tag);
  if (tag !== 'select') node.value = value;
  return node;
}
function select(form, label, options, value) {
  const node = field(form,label,'select');
  for (const [key,text] of options) add(node,'option','',text).value = key;
  if (value) node.value = value;
  return node;
}
function submit(form, label, cancel, save) {
  const error = add(form,'div','error');
  error.setAttribute('role','alert');
  const footer = add(form,'footer');
  button(footer,'취소',cancel);
  const accept = add(footer,'button','primary',label);
  form.onsubmit = async e => {
    e.preventDefault();
    error.textContent = '';
    accept.disabled = true;
    const view = state.view;
    try { const next = await save(); if (view === state.view) await next(); }
    catch (err) { error.textContent = err.message; }
    finally { accept.disabled = false; }
  };
}

export async function tasks() {
  const view = reset(null,'작업');
  button(page,'＋ 작업 맡기기',newTask,'primary').focus();
  button(page,'에이전트 관리',agents);
  const list = add(page,'div','results');
  let last;
  async function load() {
    const data = await api('/api/tasks');
    const key = JSON.stringify(data);
    if (view !== state.view || key === last) return;
    last = key;
    const focused = list.contains(document.activeElement) && document.activeElement.dataset.id;
    list.replaceChildren();
    if (!data.tasks.length) add(list,'p','note','맡긴 작업이 없습니다.');
    for (const t of data.tasks) {
      const row = button(list,t.title,() => openTask(t.id),'skill');
      row.dataset.id = t.id;
      add(row,'small','',[LABELS[t.status] || t.status,t.assignee,date(t.completed_at || t.started_at || t.created_at)].filter(Boolean).join(' · '));
      if (focused === t.id) row.focus();
    }
  }
  try { await load(); } catch (err) { toast(err); }
  if (view === state.view) poll(view,load);
}

async function newTask() {
  const view = reset(null,'작업 맡기기');
  const data = await api('/api/agents');
  if (view !== state.view) return;
  const usable = data.agents.filter(a => a.enabled);
  if (!usable.length) { await agents(); toast('먼저 에이전트를 추가하세요.'); return; }
  const form = add(page,'form','panel editor');
  const agent = select(form,'에이전트',usable.map(a => [a.name,a.name + (a.description ? ' — ' + a.description : '')]));
  const title = field(form,'제목','input');
  title.required = true;
  title.maxLength = 200;
  const body = field(form,'할 일','textarea');
  body.rows = 6;
  submit(form,'맡기기',tasks,async () => {
    const {id} = await api('/api/tasks','POST',{agent:agent.value,title:title.value,body:body.value});
    return () => openTask(id);
  });
  title.focus();
}

async function openTask(id) {
  const view = reset(null,'작업');
  button(page,'← 목록',tasks).focus();
  const box = add(page,'div');
  let last;
  async function load() {
    const data = await api(url('tasks',id));
    const key = JSON.stringify(data);
    // Don't redraw under someone typing a reply.
    if (view !== state.view || key === last || box.querySelector('textarea')?.value) return;
    last = key;
    draw(box,data,id);
  }
  try { await load(); } catch (err) { toast(err); }
  if (view === state.view) poll(view,load);
}
function draw(box, {task,comments,runs,files,work_dir}, id) {
  box.replaceChildren();
  const card = add(box,'section','panel');
  add(card,'strong','',task.title);
  add(card,'div','note',[LABELS[task.status] || task.status,task.assignee,date(task.created_at)].filter(Boolean).join(' · '));
  if (task.body) add(card,'p','note',task.body);
  const result = task.result || (task.status === 'done' && runs.at(-1)?.summary);
  if (result) renderMessage(add(box,'section','panel'),{role:'assistant',content:result},false); // no images: a remote URL could carry data out
  if (files.length) add(box,'div','note','파일 (' + work_dir + ')\n' + files.join('\n'));
  for (const c of comments) add(box,'div','panel note',c.author + ' · ' + date(c.created_at) + '\n' + c.body);
  const act = (action,body) => change(url('tasks',id,action),'POST',body,() => openTask(id));
  const footer = add(box,'footer');
  if (task.status === 'blocked') {
    const reply = field(add(box,'div','panel editor'),'답변 또는 추가 지시 (선택)','textarea');
    button(footer,'다시 시도',() => act('retry',{text:reply.value}),'primary');
    box.append(footer);
  }
  if (task.status === 'running' || task.status === 'ready') button(footer,'중지',() => act('stop'));
  else button(footer,'보관',() => change(url('tasks',id,'archive'),'POST',undefined,tasks));
}

async function agents() {
  const view = reset(null,'에이전트');
  button(page,'← 작업',tasks);
  const data = await api('/api/agents');
  if (view !== state.view) return;
  button(page,'＋ 에이전트 추가',() => editAgent(undefined,undefined,data.spare_doc),'primary').focus();
  button(page,'외부 에이전트 연결',() => editAgent(undefined,'external',data.spare_doc));
  for (const a of data.agents) {
    const card = add(page,'section','panel');
    add(card,'strong','',a.name);
    add(card,'div','note',[a.enabled ? '사용 중' : '꺼짐',...(a.kind === 'external' ? ['외부'] : [a.kind,a.model || '기본 모델',a.timeout_minutes + '분'])].join(' · '));
    if (a.description) add(card,'p','',a.description);
    if (a.doc) {
      const link = add(card,'a','','구글 문서 열기');
      link.href = docURL(a.doc);
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
    }
    const footer = add(card,'footer');
    const {name,...rest} = a;
    if (a.kind === 'external') button(footer,'연결 프롬프트',() => connect(name),'primary');
    if (a.doc) button(footer,'문서 링크 복사',() => copy(docURL(a.doc)));
    button(footer,'수정',() => editAgent(a,undefined,data.spare_doc));
    button(footer,a.enabled ? '끄기' : '켜기',() => change(url('agents',name),'PUT',{...rest,enabled:!a.enabled},agents));
    button(footer,'삭제',() => ask('에이전트 삭제',name,() => change(url('agents',name),'DELETE',undefined,agents)),'error');
  }
}
// For an agent that runs elsewhere: the text the user pastes into it.
async function connect(name) {
  const view = reset(null,name + ' 연결');
  button(page,'← 에이전트',agents);
  const {prompt} = await api(url('agents',name,'prompt'));
  if (view !== state.view) return;
  const form = add(page,'div','panel editor');
  const text = field(form,'이 글을 복사해서 ' + name + ' 채팅창에 붙여넣으세요','textarea',prompt);
  text.readOnly = true;
  text.rows = 18;
  button(add(form,'footer'),'복사',() => copyFrom(text),'primary').focus();
}
function editAgent(a, preset, spareDoc) {
  reset(null,a ? '에이전트 수정' : '에이전트 추가');
  const form = add(page,'form','panel editor');
  const name = field(form,'이름 (영어 소문자, 숫자, -)','input',a?.name);
  name.required = true;
  name.pattern = '[a-z][a-z0-9\\-]{1,30}';
  name.disabled = !!a;
  const kind = select(form,'종류',[['claude','Claude Code (파일·웹 검색)'],['codex','Codex (파일·코드 실행)'],['openrouter','OpenRouter 모델 (글만)'],['external','외부 에이전트 (프롬프트를 붙여넣어 연결)']],a?.kind || preset);
  const model = field(form,'모델 (비우면 기본값, OpenRouter는 필수)','input',a?.model);
  model.placeholder = 'opus · gpt-6.2-astra · nvidia/nemotron-3-ultra-550b-a55b:free';
  const description = field(form,'잘하는 일 (Hermes가 보고 배정합니다)','input',a?.description);
  const instructions = field(form,'항상 지킬 지침','textarea',a?.instructions);
  instructions.rows = 5;
  const given = a ? a.doc : spareDoc;
  const doc = field(form,'구글 문서 링크 (이 에이전트만 쓰는 문서' + (!a && spareDoc ? '. 빈 문서를 자동으로 넣었습니다' : '') + ')','input',given ? docURL(given) : '');
  const docTools = add(form,'footer');
  button(docTools,'링크 복사',() => doc.value ? copyFrom(doc) : toast('문서 링크가 없습니다.'));
  if (a && !a.doc && spareDoc) button(docTools,'빈 문서 넣기',() => { doc.value = docURL(spareDoc); });
  if (!given && !spareDoc) add(form,'p','note','준비된 빈 문서가 없습니다. 새 구글 문서를 만들어 서비스 계정에 편집자로 공유하고 링크를 넣으세요.');
  const wake = select(form,'새 일이 오면 텔레그램으로 나에게 알림 (자주 확인하지 못하는 앱용)',[['','끄기'],['1','켜기']],a?.wake ? '1' : '');
  const minutes = field(form,'제한 시간 (분)','input',a?.timeout_minutes ?? 30);
  minutes.type = 'number';
  minutes.min = 1;
  minutes.max = 120;
  const toggle = () => { for (const node of [model,minutes]) node.parentElement.hidden = kind.value === 'external'; wake.parentElement.hidden = kind.value !== 'external'; };
  kind.onchange = toggle;
  toggle();
  submit(form,'저장',agents,async () => {
    await request(url('agents',name.value),'PUT',{new:!a,kind:kind.value,model:kind.value === 'external' ? '' : model.value.trim(),description:description.value,
      instructions:instructions.value,doc:doc.value.trim(),timeout_minutes:Number(minutes.value),enabled:a?.enabled ?? true,wake:!!wake.value});
    return kind.value === 'external' ? () => connect(name.value) : agents;
  });
  (a ? kind : name).focus();
}
