import {$,add,button,pop,close,ask,toast,popup} from './ui.js';
import {api,path,request,sessionsPath} from './api.js';
import {state} from './state.js';
import {reset,openChat} from './chat.js';
import {download} from './messages.js';
import {openClaude} from './claude.js';

const mobile = matchMedia('(max-width: 760px)');
export function drawer(open) {
  $('#app').classList.toggle('open',open);
  $('main').inert = open;
  $('#menu').setAttribute('aria-expanded',String(open));
  if (open) $('#newChat').focus();
}
mobile.onchange = () => { if (!mobile.matches) drawer(false); };
$('#menu').onclick = () => drawer(true);
$('#shade').onclick = () => { drawer(false); $('#menu').focus(); };
$('#newChat').onclick = () => reset();
document.addEventListener('keydown',e => {
  if ($('#app').hidden || $('dialog').open) return;
  if (e.key === 'Escape') {
    if (popup.matches(':popover-open')) { e.preventDefault(); close(); }
    else if ($('.open')) $('#shade').click();
    return;
  }
  if (!e.ctrlKey && !e.metaKey) return;
  if (e.key.toLowerCase() === 'k') {
    e.preventDefault();
    close();
    drawer(mobile.matches);
    $('#search').focus();
    $('#search').select();
  }
  if (e.shiftKey && e.key.toLowerCase() === 'o') { e.preventDefault(); reset(); }
});

export function header() {
  const s = state.active;
  $('#more').hidden = $('#info').hidden = !s;
  $('#badge').hidden = !s?.model;
  $('#badge').textContent = s?.model || '';
  if (s) $('#title').textContent = s.title || 'Untitled';
}
let revision = 0;
export async function refresh() {
  const token = ++revision;
  // Hermes and Claude Code are separate servers: one being down must not hide the other's chats.
  const [hermes,claude] = await Promise.allSettled([api(sessionsPath),api('/api/claude/sessions')]);
  if (token !== revision || $('#app').hidden) return;
  if (hermes.value) state.sessions = hermes.value.data.filter(s => s.id != null);
  if (claude.value) state.claudeSessions = claude.value.sessions;
  const current = state.sessions.find(s => s.id === state.active?.id);
  if (current) state.active = current;
  list();
  const failed = [hermes,claude].find(r => r.status === 'rejected');
  if (failed) throw failed.reason;
}
const time = s => s.updated ?? (s.last_active ?? s.started_at ?? 0)*1000; // `updated`: Claude Code
function group(s) {
  if (s.pinned) return '고정';
  const now = new Date(), then = new Date(time(s));
  const day = d => Date.UTC(d.getFullYear(),d.getMonth(),d.getDate());
  const age = (day(now)-day(then))/86400000;
  return age <= 0 ? '오늘' : age === 1 ? '어제' : age < 7 ? '지난 7일' : '이전';
}
export function list() {
  header();
  const nav = $('#sessions'), q = $('#search').value.trim().toLowerCase();
  nav.replaceChildren();
  const groups = new Map(['고정','오늘','어제','지난 7일','이전'].map(k => [k,[]]));
  for (const s of state.sessions) {
    if (s.archived && !$('#archived').checked) continue;
    if ([s.title,s.preview].join(' ').toLowerCase().includes(q)) groups.get(group(s)).push(s);
  }
  for (const s of state.claudeSessions)
    if (('claude ' + s.title).toLowerCase().includes(q)) groups.get(group(s)).push({...s,claude:true});
  for (const [label,items] of groups) {
    if (!items.length) continue;
    items.sort((a,b) => time(b)-time(a));
    add(nav,'h2','',label);
    for (const s of items) {
      const active = s.id === (s.claude ? state.claude : state.active)?.id;
      const row = add(nav,'div',active ? 'row active' : 'row');
      const title = s.title || s.preview || 'Untitled';
      const link = button(row,(s.claude ? (s.running ? '● ' : '') + 'Claude · ' : s.archived ? '보관 · ' : '')+title,
        () => s.claude ? openClaude(s) : openChat(s));
      link.title = title;
      if (active) link.setAttribute('aria-current','true');
      if (!s.claude) button(row,'•••',b => menu(b,s)).setAttribute('aria-label',title+' 메뉴');
    }
  }
  if (q && !nav.childElementCount) add(nav,'p','note','검색 결과가 없습니다.');
}
$('#search').oninput = $('#archived').onchange = list;
function menu(anchor,s) {
  const url = path(s.id), title = s.title || 'Untitled';
  async function patch(body) {
    const {session} = await api(url,'PATCH',body);
    Object.assign(s,body,session);
    list();
    await refresh();
  }
  pop(anchor,box => {
    const item = (label,fn) => button(box,label,() => { close(); return fn(); });
    item(s.pinned ? '고정 해제' : '고정',() => patch({pinned:!s.pinned}));
    item('이름 변경',() => ask('이름 변경',title,name => patch({title:name}),true));
    item('대화 분기',async () => {
      const {session} = await api(url+'/fork','POST',{});
      state.sessions.unshift(session);
      await openChat(session);
    });
    item('Markdown 내보내기',async () => download(title,(await api(url+'/messages')).data));
    item(s.archived ? '보관 해제' : '보관',() => patch({archived:!s.archived}));
    item('삭제',() => ask('대화 삭제',title,async () => {
      await request(url,'DELETE');
      state.sessions = state.sessions.filter(x => x.id !== s.id);
      if (state.active?.id === s.id) reset();
      else list();
    })).classList.add('error');
  });
}
$('#more').onclick = () => menu($('#more'),state.active);
$('#info').onclick = async () => {
  const s = state.active;
  try {
    const {session:d} = await api(path(s.id));
    if (state.active?.id !== s.id) return;
    pop($('#info'),box => {
      add(box,'strong','','대화 정보');
      for (const [label,value] of Object.entries({
        '메시지':d.message_count,'도구 호출':d.tool_call_count,'입력 토큰':d.input_tokens,
        '출력 토큰':d.output_tokens,'추론 토큰':d.reasoning_tokens,'캐시 읽기':d.cache_read_tokens,
        '실제 비용 (USD)':d.actual_cost_usd,'예상 비용 (USD)':d.estimated_cost_usd
      })) add(box,'div','note',label+' · '+(value?.toLocaleString(undefined,{maximumFractionDigits:8}) ?? '—'));
    });
  } catch (err) { toast(err); }
};
