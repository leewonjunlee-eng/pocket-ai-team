import {$,add,button,filterBox,toast} from './ui.js';
import {api,request} from './api.js';
import {state} from './state.js';
import {reset} from './chat.js';
import {refresh} from './sidebar.js';
import {initModels,useHermes,getSkills,insertSkill,matchSkill} from './composer.js';
import {jobs} from './jobs.js';
import {tasks} from './tasks.js';
import {openClaude} from './claude.js';
import {works} from './works.js';

const page = $('#page'), app = $('#app');
let interval, health;
function login() {
  clearInterval(interval);
  $('dialog').close();
  app.hidden = true;
  $('#auth').hidden = false;
  state.sessions = [];
  state.claudeSessions = [];
  $('#search').value = '';
  $('#archived').checked = false;
  reset();
  $('#password').value = '';
  $('#password').focus();
}
document.addEventListener('unauthorized',login);
async function check() {
  try { health = await api('/api/health'); }
  catch (err) { health = null; toast(err); }
  $('#dot').classList.toggle('ok',health?.status === 'ok');
  $('#dot').title = health?.status || 'offline';
  $('#settings').setAttribute('aria-label','설정 및 상태 · '+$('#dot').title);
  const status = $('#health');
  if (!status) return;
  status.replaceChildren();
  add(status,'strong','','Hermes · '+$('#dot').title);
  if (!health) return;
  add(status,'div','note',[health.version,health.provider,health.model].filter(Boolean).join(' · '));
  add(status,'div','','실행 중 · '+(health.active_runs ?? '—'));
  for (const [key,value] of Object.entries({telegram:'—',api_server:'—',...health.platforms}))
    add(status,'div','',key+' · '+value);
}
$('#settings').onclick = async () => {
  const view = reset(null,'설정 및 상태');
  button(page,'Sign out',async () => { await request('/api/logout','POST'); login(); }).focus();
  add(page,'div','panel').id = 'health';
  check();
  add(page,'h3','','도구 모음');
  try {
    const {data} = await api('/api/toolsets');
    if (view !== state.view) return;
    for (const t of data) {
      const panel = add(page,'details','panel');
      add(panel,'summary','',(t.label || t.name)+' · '+(t.enabled ? '활성' : '비활성')+' · '+(t.configured ? '설정됨' : '미설정'));
      add(panel,'p','',t.description);
      add(panel,'p','note',t.tools?.join(', '));
    }
  } catch (err) { toast(err); }
};
$('#skills').onclick = async () => {
  const view = reset(null,'스킬');
  try {
    const data = await getSkills();
    if (view !== state.view) return;
    filterBox(page,'스킬 검색',(list,q) => {
      for (const s of data.filter(item => matchSkill(item,q))) {
        const b = button(list,'/'+s.name,() => { reset(); useHermes(); insertSkill(s.name); },'skill');
        add(b,'small','',[s.category,s.description].filter(Boolean).join(' · '));
      }
    });
  } catch (err) { toast(err); }
};
$('#jobs').onclick = jobs;
$('#works').onclick = $('#quick').onclick = () => works().catch(toast);
$('#tasks').onclick = tasks;
$('#office').onclick = () => {
  reset(null, '오피스');
  const panel = add(page, 'div');
  const office = window.HermesOffice.mount(panel, {
    endpoint: '/api/tasks', assetBase: '/office/', thresholds: { runningNoHeartbeatMaxMs: 30 * 60 * 1000 },
    taskDetail: id => api('/api/tasks/' + encodeURIComponent(id))
  });
  const observer = new MutationObserver(() => {
    if (!panel.isConnected) { observer.disconnect(); office.destroy(); }
  });
  observer.observe(page, {childList: true});
  office.start();
};
// Telegram alerts link to #claude=<session id>.
function openLinked() {
  const id = location.hash.match(/^#claude=([0-9a-f-]{36})$/)?.[1];
  if (!id || app.hidden) return;
  history.replaceState(null,'',location.pathname);
  openClaude({id});
}
window.addEventListener('hashchange',openLinked);
async function start() {
  try {
    await request('/api/me');
    $('#auth').hidden = true;
    app.hidden = false;
    reset();
    openLinked();
    check();
    interval = setInterval(check,60000);
    await Promise.all([refresh(),initModels()]);
  } catch (err) {
    if (!app.hidden) toast(err);
    else if ($('#auth').hidden) {
      login();
      $('#loginError').textContent = err.message;
    }
  }
}
$('#login').onsubmit = async e => {
  e.preventDefault();
  $('#loginError').textContent = '';
  $('#login button').disabled = true;
  try {
    await request('/api/login','POST',{password:$('#password').value});
    $('#password').value = '';
    await start();
  } catch (err) { $('#loginError').textContent = err.message; }
  finally { $('#login button').disabled = false; }
};
start();
