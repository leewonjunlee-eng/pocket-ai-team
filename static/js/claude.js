// Claude Code chat: same thread and composer as Hermes, but runs live at /api/claude (claude_chat.py).
// A run outlives this page, so a dropped stream is simply replayed from its start.
import {$,add,button,close,pop,toast} from './ui.js';
import {api,request} from './api.js';
import {state} from './state.js';
import {reset} from './chat.js';
import {renderMessage} from './messages.js';
import {stream} from './stream.js';
import {claudeBody,claudeModel,combine,payload,photoURL,restore,update} from './composer.js';
import {list,refresh} from './sidebar.js';

const RETRY_MS = 2000, MAX_RETRIES = 300;
const MODES = {
  ask:['매번 묻기','명령 실행과 파일 수정마다 묻습니다.'],
  edits:['부분 허용','프로젝트 폴더 안의 파일 수정은 묻지 않고, 명령 실행은 묻습니다.'],
  full:['전체 허용','이 대화에서는 앞으로 묻지 않습니다. sudo와 삭제를 포함해 서버의 모든 명령이 바로 실행됩니다.'],
};
const thread = $('#thread'), scroll = $('#scroll');
const bottom = () => { scroll.scrollTop = scroll.scrollHeight; };

const heading = text => { $('#title').textContent = 'Claude Code' + (text ? ' · ' + text.slice(0,60) : ''); };

export async function openClaude(session) {
  const view = reset();
  state.claude = {id:session.id,mode:'ask'};
  heading(session.title);
  $('main').classList.remove('empty');
  state.loading = true;
  list();
  update();
  try {
    const {messages,run,mode,model} = await api('/api/claude/sessions/' + encodeURIComponent(session.id) + '/messages');
    if (view !== state.view) return;
    Object.assign(state.claude,{mode,model});
    for (const m of messages) renderMessage(thread,m);
    state.loading = false;
    if (run) {
      renderMessage(thread,{role:'user',content:run.message});
      follow(newTurn(),run.id);
    }
    bottom();
  } catch (err) { if (view === state.view) { state.loading = false; toast(err); } }
  finally { if (view === state.view) { update(); $('#prompt').focus(); } }
}

async function setMode(chat,mode) {
  if (chat.id) await request('/api/claude/sessions/' + encodeURIComponent(chat.id) + '/mode','POST',{mode});
  chat.mode = mode; // a new chat sends it with its first message
  update();
}
$('#claudeMode').onclick = () => {
  const chat = state.claude, anchor = $('#claudeMode');
  pop(anchor,box => {
    for (const [mode,[label,note]] of Object.entries(MODES)) {
      const row = button(box,(chat.mode === mode ? '✓ ' : '') + label,async () => {
        if (mode !== 'full' || chat.mode === 'full') { close(); return setMode(chat,mode); }
        pop(anchor,sure => {
          add(sure,'p','error',note);
          button(sure,'확인 · 전체 허용',() => { close(); return setMode(chat,mode); });
          button(sure,'취소',close);
        });
      },'skill');
      add(row,'small','',note);
    }
  });
};

// Messages sent while Claude works wait on the server, so they are answered in order even if this page is closed.
function showQueue(turn,queue) {
  if (turn !== state.turn) return;
  turn.queue = queue;
  const items = [...queue,...turn.late.map(late => ({late,...claudeBody(late)}))]; // late: only this page has it
  const box = $('#queue');
  box.replaceChildren();
  box.hidden = !items.length;
  if (items.length) add(box,'div','note','대기 중 ' + items.length + '개 · 지금 작업이 끝나면 차례로 보내요');
  for (const item of items) {
    const row = add(box,'div','waiting-message');
    add(row,'span','',[item.photos?.length ? '📷 ' + item.photos.length : '',item.text ?? item.message].filter(Boolean).join(' '));
    button(row,'×',async () => {
      if (!item.id) { turn.late.splice(turn.late.indexOf(item.late),1); showQueue(turn,turn.queue); return; }
      try { await request(turn.path + '/queue/' + encodeURIComponent(item.id) + '/cancel','POST'); }
      catch (err) { toast(err); }
    }).setAttribute('aria-label','대기 메시지 취소');
  }
}
async function enqueue(turn,message) {
  turn.steering = true; // one at a time keeps the order
  update();
  try { await request(turn.path + '/queue','POST',claudeBody(message)); }
  catch (err) {
    if (turn !== state.turn) return claudeSend(message);
    // 409: the turn is just ending. 404: a server from before the queue. Both go out as the next turn.
    if (err.status === 409 || err.status === 404) { turn.late.push(message); showQueue(turn,turn.queue); }
    else { toast(err); restore([message]); }
  } finally { turn.steering = false; update(); }
}

function newTurn() {
  const chat = state.claude;
  const turn = {queue:[],late:[],onQueue(items) { showQueue(turn,items); },onChoice(choice) { if (MODES[choice]) { chat.mode = choice; update(); } },controller:new AbortController(),answer:add(thread,'div','answer'),update};
  state.turn = turn;
  update();
  return turn;
}

export async function claudeSend(message) {
  if (state.turn) return enqueue(state.turn,message);
  const chat = state.claude;
  $('main').classList.remove('empty');
  renderMessage(thread,{role:'user',content:message,timestamp:Date.now()});
  const turn = newTurn();
  bottom();
  try {
    const run = await api('/api/claude/runs','POST',{...claudeBody(message),model:claudeModel(chat),
      ...(chat.id ? {session_id:chat.id} : {mode:chat.mode})});
    const first = !chat.id;
    chat.id = run.session_id;
    if (first && turn === state.turn) heading(claudeBody(message).message || '사진');
    refresh().catch(toast);
    if (turn === state.turn) await follow(turn,run.id);
  } catch (err) {
    if (turn !== state.turn) return;
    state.turn = null;
    add(turn.answer,'div','error',err.message);
    restore([message]);
  }
}

export async function claudeStop() {
  const turn = state.turn;
  if (!turn?.id) return;
  turn.stopped = true;
  try { await request(turn.path + '/stop','POST'); } // keep the stream: it reports the end
  catch (err) { toast(err); }
}

async function follow(turn,id) {
  const {signal} = turn.controller;
  turn.id = id;
  turn.path = '/api/claude/runs/' + encodeURIComponent(id);
  update();
  for (let i = 0; i < MAX_RETRIES; i++) {
    turn.answer.replaceChildren();
    try {
      const res = await request(turn.path + '/stream','GET',undefined,signal);
      if (await stream(res.body,turn.answer,turn)) break;
    } catch (err) {
      if (signal.aborted) return;
      if (!(err instanceof TypeError)) { // TypeError: the network dropped. Anything else is an answer from the server.
        add(turn.answer,'div','error',err.message + ' · 대화를 다시 열어 보세요.');
        break;
      }
    }
    if (signal.aborted) return;
    await new Promise(resolve => setTimeout(resolve,RETRY_MS));
    if (signal.aborted) return;
  }
  if (turn !== state.turn) return;
  const next = turn.stopped ? [] : turn.late;
  const unsent = [...turn.queue.map(item => payload(item.text,(item.photos || []).map(photoURL))),...turn.stopped ? turn.late : []]; // their turn never came: give them back
  turn.late = [];
  showQueue(turn,[]);
  state.turn = null;
  if (unsent.length) restore(unsent);
  update();
  refresh().catch(toast);
  if (next.length) claudeSend(combine(next));
}
