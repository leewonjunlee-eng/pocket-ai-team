import {api,request,path,runPath,sessionsPath} from './api.js';
import {$,add,toast,close} from './ui.js';
import {state} from './state.js';
import {renderMessage,visible} from './messages.js';
import {stream} from './stream.js';
import {newChat,update,clearDraft,options,rememberSession,syncModel} from './composer.js';
import {list,refresh,drawer} from './sidebar.js';
import {claudeSend,claudeStop} from './claude.js';

const thread = $('#thread'), scroll = $('#scroll');
let pollTimer, history;
function bottom() { scroll.scrollTop = scroll.scrollHeight; }
export function reset(session = null, page = '') {
  state.view++;
  clearTimeout(pollTimer);
  history?.abort();
  state.turn?.controller.abort();
  state.turn = null;
  $('#queue').hidden = true;
  state.active = session;
  state.claude = null;
  if (!session && !page) newChat();
  state.loading = !!session;
  drawer(false);
  close();
  thread.replaceChildren();
  $('#page').replaceChildren();
  $('#page').hidden = !page;
  $('#scroll').hidden = $('#dock').hidden = !!page;
  $('main').classList.toggle('empty',!session && !page);
  clearDraft();
  syncModel();
  list();
  $('#title').textContent = page || session?.title || (session ? 'Untitled' : '');
  if (!session && !page) $('#prompt').focus();
  return state.view;
}

export async function openChat(session) {
  reset(session);
  add(thread,'div','note','불러오는 중…');
  await readHistory(true);
}

async function readHistory(initial, deadline = Date.now()+600000) {
  const {active} = state;
  const controller = history = new AbortController();
  const {signal} = controller;
  let again = !initial;
  try {
    const {data} = await api(path(active.id)+'/messages','GET',undefined,signal);
    if (signal.aborted) return;
    const messages = data.filter(visible);
    again = messages.filter(m => m.role !== 'tool').at(-1)?.role === 'user';
    if (initial || !again) {
      const follow = initial || scroll.scrollHeight-scroll.scrollTop-scroll.clientHeight < 90;
      thread.replaceChildren();
      for (const m of messages) renderMessage(thread,m);
      if (again) add(thread,'div','note waiting','아직 작업 중…');
      if (follow) bottom();
    }
  } catch (err) {
    if (signal.aborted) return;
    if (initial) thread.replaceChildren();
    toast(err);
  } finally {
    if (!signal.aborted) {
      state.loading = false;
      update();
      if (again && Date.now()+3000 <= deadline)
        pollTimer = setTimeout(() => readHistory(false,deadline),3000);
      else $('.waiting')?.remove();
    }
  }
}

// A dropped stream can still have a live server-side run.
async function recover(turn) {
  const {signal} = turn.controller;
  const status = add(turn.answer,'div','note','아직 작업 중…');
  const deadline = Date.now() + 600000;
  try {
    while (!signal.aborted && Date.now() < deadline) {
      const run = await api(runPath(turn.id),'GET',undefined,signal);
      if (run.status === 'completed') return false;
      if (run.status === 'failed' || run.status === 'cancelled') {
        const message = run.error?.message || run.error || run.status;
        add(turn.answer,'div','error',message);
        toast(message);
        return true;
      }
      status.textContent = run.status === 'waiting_for_approval' ? '승인 대기 중 · 연결이 끊어졌습니다.' : '아직 작업 중…';
      await new Promise(resolve => {
        const timer = setTimeout(done,3000);
        function done() {
          clearTimeout(timer);
          signal.removeEventListener('abort',done);
          resolve();
        }
        signal.addEventListener('abort',done,{once:true});
      });
    }
    return true;
  } catch (err) {
    toast(err);
    return false;
  } finally { status.remove(); }
}

export async function stop() {
  if (state.claude) return claudeStop();
  const turn = state.turn;
  if (!turn) return;
  turn.controller.abort();
  if (!turn.id) { toast('실행 ID를 받기 전에 연결을 중단했습니다.'); return; }
  try { await request(runPath(turn.id)+'/stop','POST'); }
  catch (err) { toast(err); }
}
async function steer(turn,text) {
  turn.steering = true;
  update();
  try {
    await request(runPath(turn.id)+'/steer','POST',{text});
    add(turn.answer,'div','note steer','↳ steered · ' + text);
    if (turn.answer.isConnected) bottom();
  } catch (err) {
    toast(err);
    if (turn.answer.isConnected) $('#prompt').value ||= text;
  } finally { turn.steering = false; update(); }
}

export async function send(message) {
  if (state.claude) return claudeSend(message);
  if (state.turn) return steer(state.turn,message);
  clearTimeout(pollTimer);
  history?.abort();
  $('.waiting')?.remove();
  $('main').classList.remove('empty');
  renderMessage(thread,{role:'user',content:message,timestamp:Date.now()});
  const turn = state.turn = {controller:new AbortController(),answer:add(thread,'div','answer'),update};
  const {signal} = turn.controller;
  update();
  bottom();
  let connected = false, finished = false;
  try {
    if (!state.active) {
      const title = Array.from(typeof message === 'string' ? message : message.find(p => p.text)?.text || '이미지').slice(0,40).join('');
      const {session} = await api(sessionsPath,'POST',{title,...options()},signal);
      if (signal.aborted) return;
      state.active = session;
      rememberSession(session.id);
    }
    const s = state.active;
    s.last_active = Date.now() / 1000; // the list is sorted by it
    state.sessions = [s,...state.sessions.filter(item => item.id !== s.id)];
    list();
    const res = await request(path(s.id)+'/chat/stream','POST',{message},signal);
    connected = true;
    finished = await stream(res.body,turn.answer,turn);
  } catch (err) {
    if (!signal.aborted) {
      toast(err);
      add(turn.answer,'div','error',err.message);
      if (!connected && typeof message === 'string') $('#prompt').value ||= message;
    }
  } finally {
    if (connected && !finished && turn.id && !signal.aborted) finished = await recover(turn);
    if (turn === state.turn) {
      const interrupted = connected && !finished && !signal.aborted;
      if (signal.aborted) add(turn.answer,'div','note','연결 중단');
      turn.controller.abort();
      state.turn = null;
      update();
      if (interrupted) readHistory(true);
      if (state.active) refresh().catch(toast);
    }
  }
}
