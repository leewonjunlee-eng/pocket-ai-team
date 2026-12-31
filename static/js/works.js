// 척척: pick a ready-made job, add photos and a few words, and get a draft to post. Server side: works.py.
import {$,add,button,copy,toast,date} from './ui.js';
import {api,request} from './api.js';
import {reset} from './chat.js';
import {state} from './state.js';

export const NAME = '척척';
const page = $('#page');
const POLL_MS = 5000, MAX_EDGE = 2048;
const STATES = {queued:'준비 중',writing:'글 쓰는 중',question:'답이 필요해요',review:'초안 확인',done:'완료',attention:'확인 필요',stopped:'중지함'};
const RUNNING = ['queued','writing'];
const url = (id,action = '') => '/api/works/' + encodeURIComponent(id) + (action && '/' + action);
const about = job => job.post?.place || job.fields.place || '사진 ' + job.photos + '장';
let timer;

function jobRow(list, job) {
  const row = button(list,about(job),() => openJob(job.id),'skill');
  add(row,'small','',[job.title,STATES[job.state],date(job.created)].join(' · '));
}

export async function works() {
  const view = reset(null,NAME);
  const {flows,jobs} = await api('/api/works');
  if (view !== state.view) return;
  add(page,'p','note','할 일을 고르고 사진이나 글만 올리면 초안을 만들어요. 게시는 확인한 뒤 직접 하세요.');
  const grid = add(page,'div','flows');
  for (const flow of flows) {
    const card = button(grid,'',() => openFlow(flow),'flow');
    add(card,'span','flow-icon',flow.icon).setAttribute('aria-hidden','true');
    add(card,'strong','',flow.title);
    add(card,'small','',flow.description);
  }
  grid.querySelector('button')?.focus();
  if (!jobs.length) return;
  add(page,'h3','','최근 업무');
  const list = add(page,'div','results');
  for (const job of jobs) jobRow(list,job);
}

// Re-encoding from pixels also drops the location and other data a phone hides in its photos.
async function shrink(file, edge, quality) {
  let image;
  try { image = await createImageBitmap(file,{imageOrientation:'from-image'}); }
  catch { throw Error(file.name + ': 이 브라우저가 열 수 없는 사진이에요. JPG나 PNG로 올려 주세요.'); }
  const scale = Math.min(1,edge / Math.max(image.width,image.height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(image.width * scale);
  canvas.height = Math.round(image.height * scale);
  const context = canvas.getContext('2d');
  context.fillStyle = '#fff';
  context.fillRect(0,0,canvas.width,canvas.height);
  context.drawImage(image,0,0,canvas.width,canvas.height);
  image.close();
  return new Promise((done,fail) => canvas.toBlob(blob => blob ? done(blob) : fail(Error('사진을 줄이지 못했어요.')),'image/jpeg',quality));
}
async function upload(id, number, blob) {
  const res = await fetch(url(id,'photos/' + number),{method:'PUT',headers:{'X-Requested-With':'hermes-web','Content-Type':'image/jpeg'},body:blob});
  if (res.status === 401) document.dispatchEvent(new Event('unauthorized'));
  if (!res.ok) throw Error((await res.json().catch(() => null))?.error?.message || '사진을 올리지 못했어요.');
}

function check(parent, label, checked) {
  const row = add(parent,'label','check');
  const box = add(row,'input');
  box.type = 'checkbox';
  box.checked = checked;
  add(row,'span','',label);
  return box;
}

function openFlow(flow) {
  const view = reset(null,flow.title);
  button(page,'← ' + NAME,works);
  const form = add(page,'form','panel editor work');
  const photos = [];
  const picker = add(form,'input');
  picker.type = 'file';
  picker.accept = 'image/*';
  picker.multiple = true;
  picker.hidden = true;
  const grid = add(form,'div','photos');
  function draw() {
    grid.replaceChildren();
    photos.forEach((photo,i) => {
      const cell = add(grid,'div','photo');
      const img = add(cell,'img');
      img.src = photo.preview;
      img.alt = '사진 ' + (i + 1);
      button(cell,'×',() => { if (busy) return; photos.splice(i,1); draw(); }).setAttribute('aria-label','사진 ' + (i + 1) + ' 빼기');
    });
    if (photos.length < flow.photos.max) {
      const more = button(grid,'',() => picker.click(),'photo add');
      add(more,'span','','＋');
      add(more,'small','',photos.length ? photos.length + '/' + flow.photos.max : '사진 올리기');
    }
    send.disabled = busy || converting || photos.length < flow.photos.min;
  }
  picker.onchange = async () => {
    const files = [...picker.files];
    picker.value = '';
    if (busy) return;
    converting++;
    draw();
    if (files.length > flow.photos.max - photos.length) toast('사진은 ' + flow.photos.max + '장까지예요. 앞에서부터 넣었어요.');
    for (const file of files.slice(0,flow.photos.max - photos.length)) {
      try {
        const blob = await shrink(file,MAX_EDGE,.9);
        // Small previews: dozens of full photos would fill a phone's memory. (The page's security policy allows data:, not blob:.)
        const small = await shrink(blob,240,.7);
        const preview = await new Promise(done => { const r = new FileReader(); r.onload = () => done(r.result); r.readAsDataURL(small); });
        if (view !== state.view) return;
        if (photos.length < flow.photos.max) photos.push({blob,preview});
        draw();
      } catch (err) { toast(err); }
    }
    converting--;
    if (view === state.view) draw();
  };
  const inputs = {};
  for (const field of flow.fields) {
    if (field.type === 'check') { inputs[field.name] = check(form,field.label,false); continue; }
    const node = add(add(form,'label','',field.label),field.type === 'textarea' ? 'textarea' : 'input');
    node.placeholder = field.hint;
    node.maxLength = 3000;
    if (field.type === 'textarea') node.rows = 4;
    inputs[field.name] = node;
  }
  const group = add(form,'fieldset');
  add(group,'legend','','글을 쓸 곳');
  const channels = flow.channels.map(c => [c.id,check(group,c.label,true)]);
  const error = add(form,'div','error');
  error.setAttribute('role','alert');
  const send = add(add(form,'footer'),'button','primary','초안 만들기');
  let busy = false, converting = 0;
  form.onsubmit = async e => {
    e.preventDefault();
    if (busy || converting) return;
    busy = send.disabled = true;
    error.textContent = '';
    const label = send.textContent;
    try {
      const {id} = await api('/api/works','POST',{flow:flow.id,photos:photos.length,
        channels:channels.filter(([,box]) => box.checked).map(([c]) => c),
        fields:Object.fromEntries(Object.entries(inputs).map(([k,n]) => [k,n.type === 'checkbox' ? n.checked : n.value]))});
      const queue = photos.map((photo,i) => [i + 1,photo.blob]), total = queue.length;
      let sent = 0;
      const worker = async () => {
        for (let next; (next = queue.shift());) {
          await upload(id,...next).catch(() => upload(id,...next)); // one more try: mobile connections drop
          send.textContent = '사진 보내는 중 ' + ++sent + '/' + total;
        }
      };
      send.textContent = '사진 보내는 중 0/' + total;
      await Promise.all([worker(),worker(),worker()]);
      await request(url(id,'start'),'POST');
      if (view === state.view) await openJob(id);
    } catch (err) { error.textContent = err.message; }
    finally { busy = false; send.textContent = label; draw(); }
  };
  draw();
  grid.querySelector('.add').focus();
}

export async function openJob(id) {
  const view = reset(null,NAME);
  button(page,'← ' + NAME,works).focus();
  const box = add(page,'div');
  let last;
  async function load() {
    const job = await api(url(id));
    const key = JSON.stringify(job);
    // Don't redraw under someone typing an answer.
    if (view !== state.view || key === last || box.querySelector('textarea')?.value) return;
    last = key;
    draw(box,job);
  }
  function poll() {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      if (view !== state.view) return;
      if (!document.hidden) await load().catch(toast);
      if (view === state.view) poll();
    },POLL_MS);
  }
  await load().catch(toast);
  if (view === state.view) poll();
}

function step(list, label, status, detail) {
  const marks = {done:'✓',now:'●',wait:'○',bad:'!'};
  const row = add(list,'li',status);
  add(row,'span','mark',marks[status]).setAttribute('aria-hidden','true');
  const text = add(row,'div');
  add(text,'strong','',label);
  if (detail) add(text,'div','note',detail);
}

function draw(box, job) {
  box.replaceChildren();
  const act = async (action,body) => { const view = state.view; await request(url(job.id,action),'POST',body); if (view === state.view) await openJob(job.id); };
  const card = add(box,'section','panel');
  add(card,'strong','',about(job));
  add(card,'div','note',[job.title,STATES[job.state],date(job.created)].join(' · '));
  const strip = add(card,'div','photos small');
  for (let n = 1; n <= job.photos; n++) {
    const img = add(add(strip,'div','photo'),'img');
    img.src = url(job.id,'photos/' + n);
    img.alt = '사진 ' + n;
    img.loading = 'lazy';
  }
  const list = add(box,'ol','steps');
  const written = !!job.post, stuck = ['attention','stopped'].includes(job.state);
  step(list,'사진 보고 글 쓰기',written ? 'done' : stuck ? 'bad' : job.state === 'question' ? 'bad' : 'now',
    written || stuck ? '' : job.state === 'question' ? '아래 질문에 답하면 이어서 해요.' : '보통 몇 분 걸려요. 이 화면은 닫아도 돼요.');
  step(list,'초안 확인하고 직접 올리기',job.state === 'done' ? 'done' : job.state === 'review' ? 'now' : 'wait','');
  if (job.message) add(box,'div','panel',job.message);
  const footer = document.createElement('footer');
  if (job.state === 'question' || job.state === 'review') {
    if (job.state === 'review') draft(box,job);
    const label = add(add(box,'div','panel editor'),'label','',job.state === 'question' ? '답' : '고칠 점이 있으면 적어 주세요');
    const text = add(label,'textarea');
    text.rows = 3;
    text.maxLength = 3000;
    const reply = async () => { const value = text.value; await act('answer',{text:value}); };
    if (job.state === 'review') button(footer,'확인 완료',() => act('finish'),'primary');
    button(footer,job.state === 'question' ? '답하고 계속' : '고쳐 쓰기',reply,job.state === 'question' ? 'primary' : '');
  } else if (job.post) {
    const details = add(box,'details','panel');
    add(details,'summary','','쓴 글 보기');
    draft(details,job);
  }
  if (stuck) button(footer,'다시 하기',() => act('retry'),'primary');
  if (RUNNING.includes(job.state) || ['question','review'].includes(job.state)) button(footer,'중지',() => act('stop'));
  if (footer.childElementCount) box.append(footer);
}
function draft(parent, job) {
  const {naver,instagram,excluded,edited = [],masked = [],notes} = job.post;
  // As this channel gets it: edited and framed. The attempt number refreshes the cache after a rewrite.
  const shown = (n,channel) => url(job.id,'photos/' + n) + '?channel=' + channel + '&v=' + (job.steps.write?.attempt || 0);
  if (naver) {
    const part = add(parent,'section','panel draft');
    add(part,'small','note','네이버 블로그');
    add(part,'strong','',naver.title);
    for (const piece of naver.body.split(/(\[사진 \d+(?::[^\]]*)?\])/)) {
      const n = Number(piece.match(/^\[사진 (\d+)(?::[^\]]*)?\]$/)?.[1]);
      if (naver.photos.includes(n)) { const img = add(part,'img'); img.src = shown(n,'naver'); img.alt = '사진 ' + n; img.loading = 'lazy'; }
      else for (const block of piece.trim().split(/\n(?=## )|(?<=^## .*)\n/m))
        if (block.trim()) add(part,block.startsWith('## ') ? 'h4' : 'p','',block.replace(/^## /,'').trim());
    }
    const tags = naver.tags.map(t => '#' + t).join(' ');
    add(part,'p','note',tags);
    button(part,'글 복사',() => copy([naver.title,naver.body,tags].join('\n\n')));
  }
  if (instagram) {
    const part = add(parent,'section','panel draft');
    add(part,'small','note','인스타그램');
    const strip = add(part,'div','photos small');
    for (const n of instagram.photos) { const img = add(add(strip,'div','photo'),'img'); img.src = shown(n,'instagram'); img.alt = '사진 ' + n; }
    add(part,'p','',instagram.caption);
    button(part,'글 복사',() => copy(instagram.caption));
  }
  if (job.post.map) add(parent,'p','note','지도에 넣을 곳: ' + job.post.map.name + ' (' + job.post.map.address + ')');
  if (edited.length) add(parent,'p','note','손본 사진: ' + edited.map(n => n + '번' + (masked.includes(n) ? ' (개인정보 가림)' : '')).join(', '));
  if (notes) {
    const details = add(parent,'details','panel');
    add(details,'summary','','조사한 내용');
    const list = add(details,'ul');
    if (notes.address) add(list,'li','','주소: ' + notes.address);
    for (const {fact,source} of notes.facts) add(list,'li','',fact + ' (' + source + ')');
  }
  if (excluded.length) add(parent,'p','note','뺀 사진: ' + excluded.map(e => e.photo + '번 (' + e.reason + ')').join(', '));
}
