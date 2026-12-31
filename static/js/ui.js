export const $ = selector => document.querySelector(selector);
export function add(parent, tag, className = '', text = '') {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  parent.append(node);
  return node;
}

let timer;
export function toast(value) {
  if (value?.name === 'AbortError') return;
  const node = $('#toast');
  node.textContent = value?.message || value;
  node.showPopover();
  clearTimeout(timer);
  timer = setTimeout(() => node.hidePopover(), 4000);
}

export function button(parent, label, action, className = '') {
  const el = add(parent, 'button', className, label);
  el.type = 'button';
  el.onclick = async () => {
    try { await action(el); } catch (err) { toast(err); }
  };
  return el;
}

export const popup = $('#popup');
export const close = () => popup.hidePopover();
let owner;
export function pop(anchor, build, keepFocus = false) {
  close();
  owner = anchor;
  popup.replaceChildren();
  build(popup);
  popup.showPopover();
  const rect = anchor.getBoundingClientRect();
  const above = rect.top > innerHeight / 2;
  popup.style.maxHeight = Math.min(innerHeight * .65,
    Math.max(120, above ? rect.top - 16 : innerHeight - rect.bottom - 16)) + 'px';
  popup.style.left = Math.max(8, Math.min(rect.left, innerWidth - popup.offsetWidth - 8)) + 'px';
  popup.style.top = (above ? rect.top - popup.offsetHeight - 6 : rect.bottom + 6) + 'px';
  anchor.setAttribute('aria-expanded','true');
  if (!keepFocus) (popup.querySelector('input,button') || popup).focus();
}
popup.tabIndex = -1;
popup.onbeforetoggle = e => {
  if (e.newState === 'closed') {
    owner?.setAttribute('aria-expanded','false');
    if (popup.contains(document.activeElement)) owner?.focus();
  }
};
window.addEventListener('resize', close);

export function ask(title, name, save, rename = false) {
  close();
  const dialog = $('dialog'), field = $('#name'), accept = $('#accept');
  $('#actionTitle').textContent = title;
  $('#warning').textContent = rename ? '' : '“' + name + '” 삭제 후에는 복구할 수 없습니다.';
  field.hidden = !rename;
  field.value = rename ? name : '';
  accept.textContent = rename ? '저장' : '삭제';
  $('#actionError').textContent = '';
  $('#cancel').onclick = () => dialog.close();
  $('#action').onsubmit = async e => {
    e.preventDefault();
    accept.disabled = true;
    try {
      if (rename && !field.value.trim()) throw Error('제목을 입력하세요.');
      await save(field.value.trim());
      dialog.close();
    } catch (err) { $('#actionError').textContent = err.message; }
    finally { accept.disabled = false; }
  };
  dialog.showModal();
  if (rename) field.select();
  else $('#cancel').focus();
}

export function filterBox(parent, placeholder, draw) {
  const input = add(parent,'input');
  input.type = 'search';
  input.placeholder = placeholder;
  input.setAttribute('aria-label',placeholder);
  const list = add(parent,'div','results');
  input.oninput = () => {
    list.replaceChildren();
    draw(list,input.value.trim().toLowerCase());
    if (!list.childElementCount) add(list,'p','note','검색 결과가 없습니다.');
  };
  input.oninput();
  input.focus();
  return input;
}

export function date(value) {
  if (value == null) return '—';
  const d = new Date(typeof value === 'number' && value < 1e12 ? value * 1000 : value);
  return isNaN(d) ? value : d.toLocaleString('ko-KR');
}

export function copy(text) {
  const box = add($('#page'),'textarea','',text);
  box.value = text;
  copyFrom(box);
  box.remove();
}
export function copyFrom(box) {
  box.select(); // navigator.clipboard does not exist on plain http
  toast(document.execCommand('copy') ? '복사했습니다.' : '복사하지 못했습니다. 글을 직접 선택해서 복사하세요.');
}
