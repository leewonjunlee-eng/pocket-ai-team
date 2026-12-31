import {$, add, button, close, filterBox, pop, popup, toast} from './ui.js';
import {api,models,path} from './api.js';
import {state} from './state.js';
import {reset, send, stop} from './chat.js';
import {header} from './sidebar.js';

const input = $('#prompt'), effort = $('#effort'), model = $('#model');
let catalog, choice = {}, images = [], reading = false, switching = false;
let skills, generation = 0, skillQuery = 0, selected = 0;
function saved(key) {
  try { return JSON.parse(localStorage.getItem('hermes:' + key)); } catch { return null; }
}
function remember(key,value) {
  try { localStorage.setItem('hermes:' + key,JSON.stringify(value)); } catch { toast('모델 선택을 저장할 수 없습니다.'); }
}
export function rememberSession(id) { remember('session:' + id,choice); }
export function options() {
  return choice.provider && choice.model ? choice : {reasoning_effort:choice.reasoning_effort};
}
// Claude Code sits in the same picker but is not a Hermes provider: its chats run at /api/claude (claude.js).
const CLAUDE = 'claude-code';
let claudeCatalog = null;
async function fetchClaude() { return claudeCatalog ??= await api('/api/claude/models'); }
export function claudeModel(chat) {
  const known = claudeCatalog?.models;
  return !known || known.some(m => m.id === chat.model) ? chat.model : claudeCatalog.default;
}
const picked = () => state.claude ? {provider:CLAUDE,model:claudeModel(state.claude)} : choice;
export function newChat() { // the last pick decides who a new chat talks to; approvals always start at "ask"
  const last = saved('last');
  state.claude = last?.provider === CLAUDE ? {id:null,mode:'ask',model:last.model} : null;
}
export function useHermes() { state.claude = null; syncModel(); }
let modelsLoad, catalogEpoch = 0;
function fetchModels() {
  if (modelsLoad) return modelsLoad;
  const load = models()
    .then(c => ({...c,providers:c.providers.filter(p => p.authenticated)}))
    .finally(() => { if (modelsLoad === load) modelsLoad = null; });
  return modelsLoad = load;
}
// OpenRouter free models: same-origin snapshot of the official OpenRouter catalog (CSP).
const FREE_URL = '/router-free.json', FREE_TIMEOUT = 10000;
const FREE_ID = /^~?[a-z0-9][\w.-]*\/[a-z0-9][\w.-]*:free$/i; // full canonical vendor/model:free only
const isFree = m => typeof m === 'string' && FREE_ID.test(m);
let free = null, freeLoad = null, freeAbort = null, freeEpoch = 0, freeView = 0;
function resetFree() {
  freeEpoch++;
  freeAbort?.abort();
  free = freeLoad = freeAbort = null;
}
function fetchFree() {
  if (free) return Promise.resolve(free);
  if (freeLoad) return freeLoad;
  const epoch = freeEpoch, ctrl = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; ctrl.abort(); },FREE_TIMEOUT);
  const load = fetch(FREE_URL,{credentials:'omit',referrerPolicy:'no-referrer',signal:ctrl.signal,headers:{Accept:'application/json'}})
    .then(async r => {
      if (!r.ok) throw Error('OpenRouter 모델 목록을 불러오지 못했습니다 (' + r.status + ').');
      const body = await r.json();
      if (!Array.isArray(body?.data)) throw Error('OpenRouter 응답 형식이 올바르지 않습니다.');
      return [...new Set(body.data.map(m => m?.id).filter(isFree))].sort((a,b) => a < b ? -1 : a > b ? 1 : 0);
    })
    .catch(err => { throw timedOut ? Error('OpenRouter 응답 시간이 초과되었습니다.') : err; })
    .then(list => { if (epoch === freeEpoch) free = list; return list; })
    .finally(() => {
      clearTimeout(timer);
      if (freeLoad === load) freeLoad = freeAbort = null;
    });
  freeAbort = ctrl;
  return freeLoad = load;
}
export async function initModels() {
  const epoch = ++catalogEpoch;
  modelsLoad = null; // don't share a fetch started under a previous epoch
  skills = catalog = null;
  resetFree();
  fetchClaude().then(update,toast);
  const next = await fetchModels();
  if (epoch !== catalogEpoch) return;
  catalog = next;
  syncModel();
}
export function syncModel() {
  const s = state.active;
  const last = saved(s ? 'session:' + s.id : 'last');
  const providers = catalog?.providers || [];
  // A free OpenRouter id is valid while openrouter is authenticated (and listed, once the list is known).
  const freeOk = m => providers.some(p => p.slug === 'openrouter') && isFree(m) && (!free || free.includes(m));
  const valid = providers.some(p => p.slug === last?.provider && p.models.includes(last.model)) ||
    (last?.provider === 'openrouter' && freeOk(last.model));
  choice = {...(valid ? last : catalog?.current)};
  if (s?.model && (!valid || last.model !== s.model)) {
    const candidates = providers.filter(p => p.models.includes(s.model));
    choice = {model:s.model,provider:s.provider || candidates.find(p => p.is_current)?.slug || candidates[0]?.slug ||
      (freeOk(s.model) ? 'openrouter' : undefined)};
  }
  if (s?.reasoning_effort) choice.reasoning_effort = s.reasoning_effort;
  update();
}
function apply(next) { // in a chat that has no messages yet
  if (next.provider !== CLAUDE) { state.claude = null; choice = next; }
  else if (state.claude) state.claude.model = next.model;
  else state.claude = {id:null,mode:'ask',model:next.model};
}
async function choose(next) {
  close();
  const toClaude = next.provider === CLAUDE, crossing = toClaude !== !!state.claude;
  if (crossing && images.length) throw Error('첨부한 사진은 다른 쪽으로 옮겨지지 않습니다. 사진을 지우고 모델을 바꾼 뒤 다시 첨부하세요.');
  if (crossing && (state.active || state.claude?.id)) { // the two do not share history
    pop(model,box => {
      add(box,'p','note',(toClaude ? 'Claude Code' : 'Hermes') + '에는 이 대화의 내용이 이어지지 않습니다. 새 대화로 시작할까요? 지금 대화는 목록에 남습니다.');
      button(box,'새 대화로 시작',() => {
        const draft = input.value;
        remember('last',next);
        reset();
        apply(next);
        input.value = draft;
        update();
        input.focus();
      });
      button(box,'취소',close);
    });
    return;
  }
  if (toClaude || crossing) {
    apply(next);
    remember('last',next);
    update();
    return;
  }
  const s = state.active;
  switching = true;
  update();
  try {
    if (s) {
      if (!next.provider) throw Error('먼저 모델을 선택하세요.');
      await api(path(s.id) + '/model','POST',next);
      s.model = next.model;
      remember('session:' + s.id,next);
    }
    remember('last',next);
    if (state.active === s) choice = next;
    header();
  } catch (err) { toast(err); }
  finally { switching = false; update(); }
}
effort.onchange = () => choose({...choice,reasoning_effort:effort.value || undefined});
model.onclick = async () => {
  const s = state.active, epoch = catalogEpoch, view = state.view;
  try {
    // Either side may be down; the other one stays usable.
    const [hermes,claude] = await Promise.allSettled([fetchModels(),fetchClaude()]);
    const next = hermes.value || {providers:[]};
    // Drop the result if initModels reset the catalog or the view/session changed meanwhile.
    if (epoch !== catalogEpoch || state.view !== view || state.active !== s) return;
    for (const r of [hermes,claude]) if (r.status === 'rejected') toast(r.reason);
    const first = !catalog && hermes.value;
    if (hermes.value) catalog = next;
    // Choice is left untouched once initialized; recover it if the initial load never landed.
    if (first) syncModel();
    // Don't open if the button went away, is hidden, or was disabled meanwhile.
    if (!model.isConnected || model.disabled || !model.getClientRects().length) return;
    const live = () => epoch === catalogEpoch && state.view === view && state.active === s && !model.disabled;
    pop(model, function providers(box) {
      freeView++; // invalidate any pending free-list render
      const short = {nous:'Nous',codex:'Codex','openai-codex':'Codex',openrouter:'OpenRouter'};
      const name = p => short[p.slug] || p.name || p.slug;
      if (!next.providers.length && !claude.value) add(box,'p','note','사용 가능한 제공자가 없습니다.');
      for (const p of next.providers) {
        const active = picked().provider === p.slug;
        const el = button(box,(active ? '✓ ' : '') + name(p) + ' · ' + p.models.length + (p.free_tier ? ' · Free' : ''),() => {
          pop(model,box => {
            freeView++;
            button(box,'← 뒤로',() => pop(model,providers));
            add(box,'h3','',name(p) + ' · ' + p.models.length + (p.free_tier ? ' · Free' : ''));
            filterBox(box,name(p) + ' 모델 검색',(list,q) => {
              for (const m of p.models) {
                if (!m.toLowerCase().includes(q)) continue;
                const current = m === picked().model && active;
                const item = button(list,(current ? '✓ ' : '') + m,() => choose({...choice,model:m,provider:p.slug}));
                if (current) item.setAttribute('aria-current','true');
              }
            });
          },true);
          popup.querySelector('input')?.focus();
        });
        if (active) el.setAttribute('aria-current','true');
        if (p.slug === 'openrouter') {
          const freeActive = active && isFree(choice.model);
          const fe = button(box,(freeActive ? '✓ ' : '') + 'OpenRouter 무료' + (free ? ' · ' + free.length : ''),
            () => openFree(providers,live));
          if (freeActive) fe.setAttribute('aria-current','true');
        }
      }
      if (claude.value) {
        const el = button(box,(state.claude ? '✓ ' : '') + 'Claude Code · ' + claude.value.models.length,() => pop(model,box => {
          freeView++;
          button(box,'← 뒤로',() => pop(model,providers));
          add(box,'h3','','Claude Code');
          add(box,'p','note','이 서버에서 직접 작업합니다. 명령 실행과 파일 수정은 승인을 받습니다.');
          for (const m of claude.value.models) {
            const current = picked().provider === CLAUDE && picked().model === m.id;
            const item = button(box,(current ? '✓ ' : '') + m.name,() => choose({provider:CLAUDE,model:m.id}));
            if (current) item.setAttribute('aria-current','true');
          }
        }));
        if (state.claude) el.setAttribute('aria-current','true');
      }
    });
  } catch (err) { toast(err); }
};
// Curated picks, shown only if present in the validated free catalog. Use-case hints, not a ranking.
const FREE_PICKS = [
  ['z-ai/glm-5.3:free','GLM 5.3 · 코딩·에이전트'],
  ['nvidia/nemotron-3-ultra-550b-a55b:free','Nemotron 3 Ultra · 추론·한국어'],
  ['google/gemma-4-31b-it:free','Gemma 4 31B · 일반 대화'],
  ['google/gemma-4-26b-a4b-it:free','Gemma 4 26B A4B · 짧은 질문'],
  ['nvidia/nemotron-3.5-lightning:free','Nemotron 3.5 Lightning · 긴 문서'],
];
function openFree(back,live,all = false) {
  const view = ++freeView, epoch = freeEpoch, label = 'OpenRouter 무료';
  const current = () => view === freeView && epoch === freeEpoch && live() &&
    popup.matches(':popover-open') && model.getAttribute('aria-expanded') === 'true';
  const isCur = m => m === picked().model && picked().provider === 'openrouter';
  const pick = (box,text,m) => {
    const item = button(box,(isCur(m) ? '✓ ' : '') + text,() => choose({...choice,model:m,provider:'openrouter'}));
    if (isCur(m)) item.setAttribute('aria-current','true');
    return item;
  };
  const render = (status,err) => {
    const picks = status === 'ready' ? FREE_PICKS.filter(([m]) => free.includes(m)) : [];
    const showAll = all || !picks.length;
    pop(model,box => {
      if (showAll && picks.length) button(box,'← 추천으로',() => openFree(back,live));
      else button(box,'← 뒤로',() => pop(model,back));
      if (status === 'ready' && !showAll) {
        add(box,'h3','',label + ' · 추천');
        add(box,'p','note','용도별 추천이며 성능 순위가 아닙니다.');
        for (const [m,text] of picks) pick(box,text,m).title = m;
        button(box,'전체 무료 모델 · ' + free.length,() => openFree(back,live,true));
        return;
      }
      add(box,'h3','',status === 'ready' ? '전체 무료 모델 · ' + free.length : label);
      if (status === 'loading') add(box,'p','note','무료 모델 목록을 불러오는 중…');
      else if (status === 'error') {
        add(box,'p','note',err?.name === 'AbortError' ? '요청이 취소되었습니다.' : err?.message || String(err));
        button(box,'다시 시도',() => openFree(back,live,all),'retry');
      } else if (!free.length) add(box,'p','note','사용 가능한 무료 모델이 없습니다.');
      else filterBox(box,label + ' 모델 검색',(list,q) => {
        for (const m of free) {
          if (m.toLowerCase().includes(q)) pick(list,m,m);
        }
      });
    },true);
    (popup.querySelector('input') || popup.querySelector('.retry') || popup.querySelector('button'))?.focus();
  };
  if (free) return render('ready');
  render('loading');
  fetchFree().then(() => { if (current()) render('ready'); },
    err => { if (current()) render('error',err); });
}

export function update() {
  const busy = reading || switching || state.loading;
  input.disabled = state.loading;
  const claude = !!state.claude;
  input.placeholder = claude ? (state.turn ? '작업 중에도 보내 두면 차례로 처리해요…' : 'Claude Code에게 시키기…') :
    state.turn ? '실행 중 추가 지시…' : 'Message Hermes…';
  input.setAttribute('aria-label',claude ? 'Message Claude Code' : 'Message Hermes');
  effort.hidden = claude;
  const mode = $('#claudeMode');
  mode.hidden = !claude;
  mode.textContent = '승인: ' + ({edits:'부분 허용',full:'전체 허용'}[state.claude?.mode] || '매번 묻기') + ' ▾';
  mode.classList.toggle('error',state.claude?.mode === 'full');
  input.style.height = 'auto';
  input.style.height = input.scrollHeight + 'px';
  const now = picked();
  const name = claude ? claudeCatalog?.models.find(m => m.id === now.model)?.name || now.model || 'Claude Code' : now.model;
  model.textContent = (name || '기본 모델') + ' ▾';
  model.title = [now.provider,now.model].filter(Boolean).join(' / ');
  effort.value = choice.reasoning_effort || '';
  model.disabled = busy || !!state.turn;
  effort.disabled = model.disabled || claude;
  $('#attach').disabled = claude ? busy : model.disabled;
  $('#stop').hidden = !state.turn;
  $('#send').disabled = busy || (!input.value.trim() && !images.length) ||
    !!(state.turn && (!state.turn.id || state.turn.steering));
  $('#send').setAttribute('aria-label',!state.turn ? 'Send message' : claude ? '대기열에 넣기' : 'Steer');
}
window.addEventListener('resize',update);
$('#stop').onclick = stop;
function thumbnails() {
  const strip = $('#images');
  strip.replaceChildren();
  images.forEach((url,i) => {
    const item = add(strip,'div');
    const img = add(item,'img');
    img.src = url;
    img.alt = '첨부 ' + (i+1);
    button(item,'×',() => { images.splice(i,1); thumbnails(); }).setAttribute('aria-label',img.alt+' 삭제');
  });
  update();
}
export function clearDraft() {
  generation++;
  skillQuery++;
  close();
  input.value = '';
  images = [];
  thumbnails();
}
export function payload(text,urls) {
  if (!urls.length) return text;
  return [...(text ? [{type:'text',text}] : []),...urls.map(url => ({type:'image_url',image_url:{url}}))];
}
function validate(message) {
  if (new Blob([JSON.stringify({message})]).size > 9 * 1024 ** 2) throw Error('전체 요청은 9 MB 이하여야 합니다.');
}
const split = message => typeof message === 'string' ? {text:message,urls:[]} :
  {text:message.filter(p => p.type === 'text').map(p => p.text).join('\n'),urls:message.filter(p => p.image_url).map(p => p.image_url.url)};
export function combine(messages) {
  const all = messages.map(split);
  return payload(all.map(m => m.text).filter(Boolean).join('\n\n'),all.flatMap(m => m.urls));
}
export function restore(messages) { // unsent: back into the draft
  const draft = split(combine([payload(input.value,images),...messages]));
  input.value = draft.text;
  images = draft.urls;
  thumbnails();
}
// Claude Code opens photos as files on the server, so each goes up by itself: no limit on how many.
const PHOTOS = '/api/claude/photos/';
export const photoURL = name => PHOTOS + name;
export function claudeBody(message) {
  const {text,urls} = split(message);
  return {message:text,photos:urls.map(url => url.slice(PHOTOS.length))};
}
async function uploadPhoto(file) {
  const res = await fetch(PHOTOS.slice(0,-1),{method:'POST',headers:{'X-Requested-With':'hermes-web','Content-Type':'application/octet-stream'},body:file});
  if (res.status === 401) document.dispatchEvent(new Event('unauthorized'));
  const data = await res.json().catch(() => null);
  if (!res.ok) throw Error(file.name + ': ' + (data?.error?.message || '사진을 올리지 못했습니다.'));
  return photoURL(data.name);
}
async function attachClaude(files) {
  const token = generation;
  reading = true;
  update();
  try {
    for (const [i,file] of files.entries()) {
      $('#attach').textContent = (i + 1) + '/' + files.length;
      try {
        const url = await uploadPhoto(file).catch(err => { // one more try: mobile connections drop
          if (err instanceof TypeError) return uploadPhoto(file);
          throw err;
        });
        if (token !== generation) return;
        images.push(url);
        thumbnails();
      } catch (err) { toast(err); }
    }
  } finally { reading = false; $('#attach').textContent = '＋'; update(); }
}
async function attach(files) {
  if ($('#attach').disabled || !files.length) return;
  if (state.claude) return attachClaude(files);
  const token = generation;
  reading = true;
  update();
  try {
    if (images.length + files.length > 6) throw Error('이미지는 최대 6개까지 첨부할 수 있습니다.');
    for (const f of files) {
      if (!/^image\/(png|jpeg|webp|gif)$/.test(f.type) || !f.size || f.size > 5 * 1024 ** 2)
        throw Error('5 MB 이하의 PNG, JPEG, WebP, GIF 이미지를 선택하세요.');
    }
    const urls = await Promise.all(files.map(f => new Promise((resolve,reject) => {
      const r = new FileReader();
      r.onload = () => resolve(r.result);
      r.onerror = () => reject(r.error);
      r.readAsDataURL(f);
    })));
    if (token !== generation) return;
    validate(payload(input.value,images.concat(urls)));
    images.push(...urls);
  } catch (err) { toast(err); }
  finally { reading = false; thumbnails(); }
}
$('#attach').onclick = () => $('#files').click();
$('#files').onchange = e => { attach([...e.target.files]); e.target.value = ''; };
input.onpaste = e => {
  if (e.clipboardData.files.length) { e.preventDefault(); attach([...e.clipboardData.files]); }
};
$('main').ondragover = e => e.preventDefault();
$('main').ondrop = e => {
  e.preventDefault();
  if (!$('#dock').hidden) attach([...e.dataTransfer.files]);
};

export function getSkills() {
  return skills ??= api('/api/skills').then(r => r.data).catch(err => { skills = null; throw err; });
}
export function insertSkill(name) {
  close();
  input.value = '/' + name + ' ';
  input.focus();
  update();
}
export const matchSkill = (s,q) => [s.name,s.category,s.description].join(' ').toLowerCase().includes(q);
input.oninput = async () => {
  update();
  const value = input.value;
  if (state.claude || !/^\/\S*$/.test(value)) { close(); return; }
  const token = ++skillQuery;
  try {
    const data = await getSkills();
    if (token !== skillQuery || input.value !== value || document.activeElement !== input) return;
    const matches = data.filter(s => matchSkill(s,value.slice(1).toLowerCase())).slice(0,50);
    if (!matches.length) { close(); return; }
    selected = 0;
    pop(input, box => {
      for (const skill of matches) {
        const b = button(box,'/'+skill.name,() => insertSkill(skill.name),'skill');
        add(b,'small','',skill.description);
      }
      box.firstChild.classList.add('selected');
    },true);
    popup.scrollTop = 0;
  } catch (err) { toast(err); }
};
input.onkeydown = e => {
  if (e.isComposing || e.keyCode === 229) return;
  if (e.key === 'Escape') skillQuery++;
  const rows = popup.querySelectorAll('.skill');
  if (popup.matches(':popover-open') && rows.length) {
    if (['ArrowUp','ArrowDown'].includes(e.key)) {
      e.preventDefault();
      rows[selected].classList.remove('selected');
      selected = (selected + (e.key === 'ArrowUp' ? -1 : 1) + rows.length) % rows.length;
      rows[selected].classList.add('selected');
      rows[selected].scrollIntoView({block:'nearest'});
      return;
    }
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); rows[selected].click(); return; }
  }
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('#composer').requestSubmit(); }
};
$('#composer').onsubmit = e => {
  e.preventDefault();
  if ($('#send').disabled) return;
  const message = payload(input.value.trim(),images);
  try { validate(message); } catch (err) { toast(err); return; }
  clearDraft();
  input.focus();
  send(message);
};
